library(tidyverse)
library(stringr)
library(readr)
library(purrr)
library(dplyr)
library(ggplot2)

# --------------------------------------------------
# 1. Data Import
# --------------------------------------------------

setwd("C:/Users/manue/OneDrive - ZHAW/Study/Semesterwork 2/Projektieren/CocoaScraper")

test1_results <- read_csv("statistical analysis/scraper_tables/combined_scraper_tables_test1.csv", show_col_types = FALSE)
test2_results <- read_csv("statistical analysis/scraper_tables/combined_scraper_tables_test2.csv", show_col_types = FALSE)

# View(test1_results)
# View(test2_results)

# --------------------------------------------------
# 2. Consistency within a Model
# --------------------------------------------------

# Compare cells from the same model across runs. The source URL identifies
# companies even when their names are spelled differently.
test2_results_clean <- test2_results %>%
  mutate(across(
    where(is.character),
    ~ na_if(str_trim(.x), "")
  )) %>%
  select(where(~ !all(is.na(.))))

required_columns <- c("AI_model", "run_number", "source_url")
if (!all(required_columns %in% names(test2_results_clean))) {
  stop("Model, run number, or source URL columns are missing for the consistency comparison.")
}
if (anyNA(test2_results_clean[required_columns])) {
  stop("Model, run number, and source URL must be present in every row.")
}

metadata_columns <- c(
  "test", "AI_model", "run_number", "date", "duration", "id", "source_url"
)
attribute_columns <- setdiff(names(test2_results_clean), metadata_columns)

if (length(attribute_columns) == 0) {
  stop("No data attributes found for the consistency comparison.")
}

duplicate_outputs <- test2_results_clean %>%
  count(AI_model, run_number, source_url) %>%
  filter(n > 1)

if (nrow(duplicate_outputs) > 0) {
  stop("Multiple rows per model, run, and company; comparison is ambiguous.")
}

consistency_by_cell <- test2_results_clean %>%
  mutate(across(
    all_of(attribute_columns),
    ~ if_else(is.na(.x), NA_character_, str_trim(as.character(.x)))
  )) %>%
  pivot_longer(
    cols = all_of(attribute_columns),
    names_to = "attribute",
    values_to = "value"
  ) %>%
  group_by(AI_model, source_url, attribute) %>%
  summarise(
    runs_compared = n_distinct(run_number),
    n_distinct_values = n_distinct(value, na.rm = FALSE),
    is_consistent = n_distinct_values == 1,
    .groups = "drop"
  ) %>%
  filter(runs_compared >= 2)

# Cells that are empty in every run are consistent; empty versus populated is not.
consistency_results <- consistency_by_cell %>%
  group_by(AI_model) %>%
  summarise(
    total_cells = n(),
    consistent_cells = sum(is_consistent),
    consistency_percentage = 100 * consistent_cells / total_cells,
    .groups = "drop"
  ) %>%
  arrange(desc(consistency_percentage))

consistency_results

consistency_plot <- ggplot(
  consistency_results,
  aes(x = reorder(AI_model, consistency_percentage), y = consistency_percentage)
) +
  geom_col(fill = "#3976a8") +
  geom_text(aes(label = sprintf("%.1f%%", consistency_percentage)), hjust = -0.1) +
  coord_flip() +
  scale_x_discrete(labels = function(x) str_replace_all(x, "_", " ")) +
  scale_y_continuous(breaks = seq(0, 100, 20), limits = c(0, 110)) +
  labs(
    title = "Consistency within a model",
    subtitle = "Percentage of cells matching across all compared runs",
    x = "Model",
    y = "Agreement (%)",
    caption = "Cells empty in every run count as matching."
  ) +
  theme_minimal()

print(consistency_plot)


# --------------------------------------------------
# 3. Consistency between Models
# --------------------------------------------------

# Compare corresponding cells from each model's first available run.
# The source URL identifies the company.
first_run_results <- test2_results_clean %>%
  group_by(AI_model) %>%
  filter(run_number == min(run_number)) %>%
  ungroup()

model_names <- sort(unique(first_run_results$AI_model))
if (length(model_names) < 2) {
  stop("At least two models are required for the model comparison.")
}

source_coverage <- first_run_results %>%
  distinct(AI_model, source_url) %>%
  count(source_url, name = "n_models")

if (any(source_coverage$n_models != length(model_names))) {
  stop("The first runs do not contain the same companies for all models.")
}

first_run_cells <- first_run_results %>%
  mutate(across(
    all_of(attribute_columns),
    ~ if_else(is.na(.x), NA_character_, str_trim(as.character(.x)))
  )) %>%
  select(AI_model, source_url, all_of(attribute_columns)) %>%
  pivot_longer(
    cols = all_of(attribute_columns),
    names_to = "attribute",
    values_to = "value"
  )

pairwise_overlap <- map_dfr(
  combn(model_names, 2, simplify = FALSE),
  function(model_pair) {
    model_1_cells <- first_run_cells %>%
      filter(AI_model == model_pair[[1]]) %>%
      select(source_url, attribute, value_1 = value)
    model_2_cells <- first_run_cells %>%
      filter(AI_model == model_pair[[2]]) %>%
      select(source_url, attribute, value_2 = value)

    inner_join(
      model_1_cells,
      model_2_cells,
      by = c("source_url", "attribute")
    ) %>%
      summarise(
        model_1 = model_pair[[1]],
        model_2 = model_pair[[2]],
        cells_with_data = sum(!is.na(value_1) | !is.na(value_2)),
        matching_cells = sum(
          !is.na(value_1) & !is.na(value_2) & value_1 == value_2
        )
      )
  }
) %>%
  mutate(
    overlap_percentage = if_else(
      cells_with_data == 0,
      NA_real_,
      100 * matching_cells / cells_with_data
    )
  ) %>%
  arrange(model_1, model_2)

# Two empty cells do not count as overlap; values are compared exactly.
overlap_matrix_data <- bind_rows(
  pairwise_overlap %>%
    select(model_1, model_2, overlap_percentage),
  pairwise_overlap %>%
    select(
      model_1 = model_2,
      model_2 = model_1,
      overlap_percentage
    ),
  tibble(
    model_1 = model_names,
    model_2 = model_names,
    overlap_percentage = 100
  )
)

overlap_matrix <- overlap_matrix_data %>%
  pivot_wider(names_from = model_2, values_from = overlap_percentage) %>%
  arrange(match(model_1, model_names)) %>%
  select(model_1, all_of(model_names)) %>%
  column_to_rownames("model_1") %>%
  as.matrix() %>%
  round(2)

print(pairwise_overlap)
print(overlap_matrix)

overlap_plot <- ggplot(
  overlap_matrix_data,
  aes(
    x = factor(model_2, levels = model_names),
    y = factor(model_1, levels = rev(model_names)),
    fill = overlap_percentage
  )
) +
  geom_tile(color = "white") +
  geom_text(aes(label = if_else(
    is.na(overlap_percentage), "n/a", sprintf("%.1f%%", overlap_percentage)
  ))) +
  scale_x_discrete(labels = function(x) str_wrap(str_replace_all(x, "_", " "), 20)) +
  scale_y_discrete(labels = function(x) str_wrap(str_replace_all(x, "_", " "), 20)) +
  scale_fill_gradient(
    low = "#f7fbff", high = "#6baed6", limits = c(0, 100),
    na.value = "grey90", name = "%"
  ) +
  coord_fixed() +
  labs(
    title = "Overlap between models",
    subtitle = "Comparison of each model's first run",
    x = "Model",
    y = "Model",
    caption = "Matching values / cells with at least one value; jointly empty cells excluded."
  ) +
  theme_minimal() +
  theme(panel.grid = element_blank())

print(overlap_plot)
attributes(test2_results_clean)
view(test2_results_clean)
