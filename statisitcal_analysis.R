# ==================================================
# CocoaScraper - Statistical analysis of the scraper outputs
#
# 1. Data preparation   : combine all raw scraper tables into one table
# 2. Test 1             : consistency within a model (across its 10 runs)
# 3. Aggregation        : majority value per model, company and attribute
# 4. Test 2             : agreement between models (majority values)
# 5. Test 3             : agreement with the hand-collected results
#
# All result tables and plots are exported to "statistical analysis/results".
# ==================================================

library(tidyverse)   # loads dplyr, tidyr, readr, stringr, purrr, ggplot2, tibble

setwd("C:/Users/manue/OneDrive - ZHAW/Study/Semesterwork 2/Projektieren/CocoaScraper")


# ==================================================
# 0. Setup: paths, shared definitions, helper functions
# ==================================================

# Input folders
raw_folder  <- "statistical analysis/scraper_tables/test_2"   # one CSV per model and run
data_folder <- "statistical analysis/scraper_tables"          # combined / aggregated data + hand results

# Output folders (created if they don't exist yet)
tables_dir <- "statistical analysis/results/tables"
plots_dir  <- "statistical analysis/results/plots"
dir.create(tables_dir, recursive = TRUE, showWarnings = FALSE)
dir.create(plots_dir,  recursive = TRUE, showWarnings = FALSE)

# Columns that describe a row rather than scraped data -> never compared
metadata_columns <- c("model", "run", "company", "id", "report_year", "source_url")

# Save a result table as CSV in the tables folder
save_table <- function(data, name) {
  write_csv(data, file.path(tables_dir, paste0(name, ".csv")))
}

# Save a plot as PNG in the plots folder
save_plot <- function(plot, name, width = 8, height = 5) {
  ggsave(
    file.path(plots_dir, paste0(name, ".png")),
    plot,
    width = width, height = height, dpi = 300, bg = "white"
  )
}

# Model names for plot labels: "gpt_4o" -> "gpt 4o"
pretty_model <- function(x) str_replace_all(x, "_", " ")

# The scrapers return different URL variants for the same company.
# Map each of them to one canonical URL per company.
normalize_source_url <- function(url) {
  case_when(
    str_detect(url, "felchlin\\.com")             ~ "https://felchlin.com",
    str_detect(url, "camillebloch\\.ch")          ~ "https://camillebloch.ch",
    str_detect(url, "idilio\\.ch")                ~ "https://idilio.ch",
    str_detect(url, "villars\\.com")              ~ "https://villars.com",
    str_detect(url, "aeschbach-chocolatier\\.ch") ~ "https://aeschbach-chocolatier.ch/nachhaltig-fair/",
    str_detect(url, "chocolatstella\\.ch")        ~ "https://www.chocolatstella.ch/de/die-welt-von-stella/nachhaltigkeit",
    TRUE ~ url
  )
}

# Sort comma-separated values alphabetically so that the order of a list
# does not matter: "Peru, Ecuador" -> "Ecuador, Peru"
sort_multi_values <- function(x) {
  map_chr(x, function(value) {
    if (is.na(value) || !str_detect(value, ",")) return(value)
    parts <- str_trim(str_split(value, ",")[[1]])
    parts <- parts[parts != ""]
    paste(sort(parts), collapse = ", ")
  })
}


# ==================================================
# 1. Data preparation
#    Combine all raw scraper tables (one per model and run) into one table
# ==================================================

# Raw files are named <model>_test2_run<number>.csv
raw_files <- list.files(
  raw_folder,
  pattern = "_test2_run[0-9]+\\.csv$",
  full.names = TRUE
)

# Read every file (semicolon-separated, UTF-16), remove JSON leftovers
# ([, ] and ") from all cells and add model and run taken from the file name
test_2_all <- map_dfr(raw_files, function(file) {
  filename <- tools::file_path_sans_ext(basename(file))

  read_delim(
    file,
    delim = ";",
    locale = locale(encoding = "UTF-16LE"),
    show_col_types = FALSE
  ) %>%
    mutate(across(everything(), ~ str_remove_all(as.character(.x), '\\[|\\]|"'))) %>%
    mutate(
      model = str_remove(filename, "_test2_run[0-9]+$"),
      run   = as.integer(str_extract(filename, "(?<=run)[0-9]+")),
      .before = 1
    )
})

# Unify URLs and company names (one spelling per company)
test_2_all <- test_2_all %>%
  mutate(
    source_url = normalize_source_url(source_url),
    company = case_when(
      company %in% c("Felchlin (Max Felchlin AG)", "Max Felchlin AG")           ~ "Felchlin",
      company %in% c("Chocolats Camille Bloch", "Chocolats Camille Bloch SA") ~ "Camille Bloch",
      company == "Idilio Origins"                                               ~ "Idilio",
      TRUE ~ company
    )
  )
  
# Some runs skipped companies. To make all runs comparable, add an empty row
# for every missing model-run-company combination. The company name of these
# rows is filled with the most frequent name used for that URL.
company_lookup <- test_2_all %>%
  filter(!is.na(company)) %>%
  count(source_url, company) %>%
  group_by(source_url) %>%
  slice_max(n, n = 1, with_ties = FALSE) %>%
  ungroup() %>%
  select(source_url, company_filled = company)

test_2_all <- test_2_all %>%
  complete(
    nesting(model, run),   # every model-run combination that exists ...
    source_url             # ... crossed with every company that occurs anywhere
  ) %>%
  left_join(company_lookup, by = "source_url") %>%
  mutate(company = coalesce(company, company_filled)) %>%
  select(-company_filled) %>%
  arrange(model, run, source_url)

write_csv(test_2_all, file.path(data_folder, "test_2_all.csv"))


# ==================================================
# 2. Test 1: Consistency within a model
#    Does a model return the same value for a company and attribute
#    in all of its runs?
# ==================================================

# Reload the combined table: read_csv assigns proper column types
test_2_all <- read_csv(file.path(data_folder, "test_2_all.csv"), show_col_types = FALSE)

# Empty strings -> NA, drop columns that are empty in every row, and sort
# list entries ("A, B") alphabetically in all data attributes, so that
# "Peru, Ecuador" and "Ecuador, Peru" count as the same value
test_2_all_clean <- test_2_all %>%
  mutate(across(where(is.character), ~ na_if(str_trim(.x), ""))) %>%
  select(where(~ !all(is.na(.x)))) %>%
  mutate(across(
    where(is.character) & !any_of(metadata_columns),
    sort_multi_values
  ))

# Data attributes = all columns except the metadata
attribute_columns <- setdiff(names(test_2_all_clean), metadata_columns)

# One row per model x company x attribute ("cell"): a cell is consistent
# if all runs return exactly the same value (NA in every run counts as the same)
consistency_by_cell <- test_2_all_clean %>%
  mutate(across(
    all_of(attribute_columns),
    ~ if_else(is.na(.x), NA_character_, str_trim(as.character(.x)))
  )) %>%
  pivot_longer(
    cols = all_of(attribute_columns),
    names_to = "attribute",
    values_to = "value"
  ) %>%
  group_by(model, source_url, attribute) %>%
  summarise(
    runs_compared = n_distinct(run),
    n_distinct_values = n_distinct(value, na.rm = FALSE),
    is_consistent = n_distinct_values == 1,
    .groups = "drop"
  ) %>%
  filter(runs_compared >= 2)

# Share of consistent cells per model
consistency_results <- consistency_by_cell %>%
  group_by(model) %>%
  summarise(
    total_cells = n(),
    consistent_cells = sum(is_consistent),
    consistency_percentage = 100 * consistent_cells / total_cells,
    .groups = "drop"
  ) %>%
  arrange(desc(consistency_percentage))

print(consistency_results)

# Bar chart: consistency per model
consistency_plot <- ggplot(
  consistency_results,
  aes(x = reorder(model, consistency_percentage), y = consistency_percentage)
) +
  geom_col(fill = "#3976a8") +
  geom_text(aes(label = sprintf("%.1f%%", consistency_percentage)), hjust = -0.1) +
  coord_flip() +
  scale_x_discrete(labels = pretty_model) +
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

# Export
save_table(consistency_by_cell, "test1_consistency_by_cell")
save_table(consistency_results, "test1_consistency_within_model")
save_plot(consistency_plot, "test1_consistency_within_model")


# ==================================================
# 3. Aggregation: one value per model, company and attribute
#    The most frequent value over all runs wins (NA counts as a value).
#    Ties -> NA, because the model gave no stable answer.
# ==================================================

aggregated_long <- test_2_all_clean %>%
  mutate(across(all_of(attribute_columns), ~ str_trim(as.character(.x)))) %>%
  pivot_longer(
    cols = all_of(attribute_columns),
    names_to = "attribute",
    values_to = "value"
  ) %>%
  # how often each value occurs per model x company x attribute
  count(model, source_url, attribute, value, name = "freq") %>%
  group_by(model, source_url, attribute) %>%
  mutate(
    runs_total = sum(freq),
    is_tie = sum(freq == max(freq)) > 1
  ) %>%
  # keep the most frequent value
  arrange(desc(freq), .by_group = TRUE) %>%
  slice(1) %>%
  ungroup() %>%
  mutate(
    majority_share = freq / runs_total,                  # share of runs with the winning value
    value = if_else(is_tie, NA_character_, value)
  )

# Wide format: one row per model and company; each attribute is followed
# by its "<attribute>_majority_share" column
test_2_aggregated <- aggregated_long %>%
  select(model, source_url, attribute, value, majority_share) %>%
  pivot_wider(
    names_from = attribute,
    values_from = c(value, majority_share),
    names_glue = "{attribute}_{.value}",
    names_vary = "slowest"
  ) %>%
  rename_with(~ str_remove(.x, "_value$"), ends_with("_value")) %>%
  type_convert(col_types = cols()) %>%
  arrange(model, source_url)

# Summary per model: how many cells ended in a tie, how clear the majorities are
aggregation_summary <- aggregated_long %>%
  group_by(model) %>%
  summarise(
    cells = n(),
    ties = sum(is_tie),
    tie_share = 100 * ties / cells,
    mean_majority_share = mean(majority_share),
    .groups = "drop"
  )

print(aggregation_summary)

# Export
write_csv(test_2_aggregated, file.path(data_folder, "test_2_aggregated.csv"))
save_table(aggregation_summary, "aggregation_summary")


# ==================================================
# 4. Test 2: Agreement between models
#    For every pair of models: share of cells where both majority values
#    are identical. Cells empty in both models are excluded.
# ==================================================

# Reload the aggregated table (keeps this test runnable on its own)
test_2_aggregated <- read_csv(
  file.path(data_folder, "test_2_aggregated.csv"),
  show_col_types = FALSE
)

# Attribute columns = everything except the keys and the majority shares
agg_attribute_columns <- test_2_aggregated %>%
  select(-model, -source_url, -ends_with("_majority_share")) %>%
  names()

model_names <- sort(unique(test_2_aggregated$model))

# Long format: one row per model x company x attribute
aggregated_cells <- test_2_aggregated %>%
  mutate(across(
    all_of(agg_attribute_columns),
    ~ if_else(is.na(.x), NA_character_, str_trim(as.character(.x)))
  )) %>%
  select(model, source_url, all_of(agg_attribute_columns)) %>%
  pivot_longer(
    cols = all_of(agg_attribute_columns),
    names_to = "attribute",
    values_to = "value"
  )

# Compare every pair of models cell by cell
pairwise_overlap <- map_dfr(
  combn(model_names, 2, simplify = FALSE),
  function(model_pair) {
    model_1_cells <- aggregated_cells %>%
      filter(model == model_pair[[1]]) %>%
      select(source_url, attribute, value_1 = value)
    model_2_cells <- aggregated_cells %>%
      filter(model == model_pair[[2]]) %>%
      select(source_url, attribute, value_2 = value)

    inner_join(model_1_cells, model_2_cells, by = c("source_url", "attribute")) %>%
      summarise(
        model_1 = model_pair[[1]],
        model_2 = model_pair[[2]],
        cells_with_data = sum(!is.na(value_1) | !is.na(value_2)),   # at least one value
        matching_cells = sum(!is.na(value_1) & !is.na(value_2) & value_1 == value_2)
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

# Full symmetric matrix (both directions of every pair + 100 % on the diagonal)
overlap_matrix_data <- bind_rows(
  pairwise_overlap %>% select(model_1, model_2, overlap_percentage),
  pairwise_overlap %>% select(model_1 = model_2, model_2 = model_1, overlap_percentage),
  tibble(model_1 = model_names, model_2 = model_names, overlap_percentage = 100)
)

overlap_matrix <- overlap_matrix_data %>%
  pivot_wider(names_from = model_2, values_from = overlap_percentage) %>%
  arrange(match(model_1, model_names)) %>%
  select(model = model_1, all_of(model_names)) %>%
  mutate(across(-model, ~ round(.x, 2)))

print(pairwise_overlap)
print(overlap_matrix)

# Heatmap: agreement between all pairs of models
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
  scale_x_discrete(labels = function(x) str_wrap(pretty_model(x), 20)) +
  scale_y_discrete(labels = function(x) str_wrap(pretty_model(x), 20)) +
  scale_fill_gradient(
    low = "#f7fbff", high = "#6baed6", limits = c(0, 100),
    na.value = "grey90", name = "%"
  ) +
  coord_fixed() +
  labs(
    title = "Agreement between models",
    subtitle = "Comparison of each model's majority value across 10 runs",
    x = "Model",
    y = "Model",
    caption = "Matching values / cells with at least one value; jointly empty cells excluded."
  ) +
  theme_minimal() +
  theme(panel.grid = element_blank())

print(overlap_plot)

# Export
save_table(pairwise_overlap, "test2_pairwise_overlap")
save_table(overlap_matrix, "test2_overlap_matrix")
save_plot(overlap_plot, "test2_agreement_between_models", width = 8, height = 7)


# ==================================================
# 5. Test 3: Agreement with hand-collected results
#    The hand-scraped values are the reference. Every cell
#    (model x company x attribute) gets one outcome:
#      match      : same value (numbers compared numerically, 12 == 12.0)
#      both empty : no value in model and hand results -> counts as match
#      mismatch   : both have a value, but different ones
#      missed     : value only in the hand results
#      extra      : value only in the model results
# ==================================================

# --- 5.1 Helper function for this test ---

# Remove JSON leftovers and extra spaces; empty strings and text nulls
# ("null", "None", "N/A", ...) become NA
null_strings <- c("", "null", "none", "na", "n/a", "nan", "-")

clean_value <- function(x) {
  x <- str_squish(str_remove_all(as.character(x), '\\[|\\]|"'))
  if_else(str_to_lower(x) %in% null_strings | is.na(x), NA_character_, x)
}

# (sort_multi_values() is defined in the setup section)

# --- 5.2 Model results (majority values), cleaned the same way ---

test_2_aggregated <- read_csv(
  file.path(data_folder, "test_2_aggregated.csv"),
  show_col_types = FALSE
)

model_attribute_columns <- test_2_aggregated %>%
  select(-any_of(metadata_columns), -ends_with("_majority_share")) %>%
  names()

model_cells <- test_2_aggregated %>%
  select(model, source_url, all_of(model_attribute_columns)) %>%
  mutate(across(all_of(model_attribute_columns), as.character)) %>%
  pivot_longer(
    cols = all_of(model_attribute_columns),
    names_to = "attribute",
    values_to = "value_model"
  ) %>%
  mutate(value_model = sort_multi_values(clean_value(value_model)))

# --- 5.3 Hand results (reference) ---

# Delimiter is detected automatically (works for "," and ";").
# If the file is UTF-16 like the raw scraper tables, add:
#   locale = locale(encoding = "UTF-16LE")
results_by_hand <- read_delim(
  file.path(data_folder, "results_by_hand.csv"),
  show_col_types = FALSE
)

results_by_hand_clean <- results_by_hand %>%
  mutate(across(everything(), clean_value)) %>%
  mutate(across(-source_url, sort_multi_values)) %>%
  mutate(source_url = normalize_source_url(source_url))

# Compare only data attributes that exist in both tables
hand_attribute_columns <- intersect(
  model_attribute_columns,
  setdiff(names(results_by_hand_clean), metadata_columns)
)

hand_cells <- results_by_hand_clean %>%
  select(source_url, all_of(hand_attribute_columns)) %>%
  pivot_longer(
    cols = -source_url,
    names_to = "attribute",
    values_to = "value_hand"
  )

# --- 5.4 Compare every cell with the reference ---

hand_comparison <- model_cells %>%
  filter(attribute %in% hand_attribute_columns) %>%
  inner_join(hand_cells, by = c("source_url", "attribute")) %>%
  mutate(
    num_model = suppressWarnings(as.numeric(value_model)),
    num_hand  = suppressWarnings(as.numeric(value_hand)),
    outcome = case_when(
      is.na(value_model) & is.na(value_hand) ~ "both empty",
      is.na(value_model)                     ~ "missed",
      is.na(value_hand)                      ~ "extra",
      !is.na(num_model) & !is.na(num_hand) &
        abs(num_model - num_hand) < 1e-9     ~ "match",
      value_model == value_hand              ~ "match",
      TRUE                                   ~ "mismatch"
    ),
    is_match = outcome %in% c("match", "both empty")
  ) %>%
  select(-num_model, -num_hand)

# --- 5.5 Scores per model ---

hand_overlap_results <- hand_comparison %>%
  group_by(model) %>%
  summarise(
    total_cells = n(),
    matches     = sum(outcome == "match"),
    both_empty  = sum(outcome == "both empty"),
    mismatches  = sum(outcome == "mismatch"),
    missed      = sum(outcome == "missed"),
    extra       = sum(outcome == "extra"),
    # main score: value match or both empty
    overlap_percentage = 100 * sum(is_match) / total_cells,
    # share of the hand values (non-empty) the model got right
    recall_percentage = 100 * matches / (matches + mismatches + missed),
    # share of the model values (non-empty) that are right
    precision_percentage = 100 * matches / (matches + mismatches + extra),
    .groups = "drop"
  ) %>%
  arrange(desc(overlap_percentage))

print(hand_overlap_results)

# Agreement per model and attribute: which attributes are hard to scrape?
hand_overlap_by_attribute <- hand_comparison %>%
  group_by(model, attribute) %>%
  summarise(
    cells = n(),
    overlap_percentage = 100 * mean(is_match),
    .groups = "drop"
  ) %>%
  arrange(attribute, desc(overlap_percentage))

# All mismatches side by side, to see whether they are real errors or formatting
hand_mismatches <- hand_comparison %>%
  filter(outcome == "mismatch") %>%
  arrange(attribute, source_url, model)

# --- 5.6 Plots ---

# Bar chart: agreement with the hand results per model
hand_overlap_plot <- ggplot(
  hand_overlap_results,
  aes(x = reorder(model, overlap_percentage), y = overlap_percentage)
) +
  geom_col(fill = "#3976a8") +
  geom_text(aes(label = sprintf("%.1f%%", overlap_percentage)), hjust = -0.1) +
  coord_flip() +
  scale_x_discrete(labels = pretty_model) +
  scale_y_continuous(breaks = seq(0, 100, 20), limits = c(0, 110)) +
  labs(
    title = "Agreement with hand-collected results",
    subtitle = "Model majority value vs. manually scraped value",
    x = "Model",
    y = "Agreement (%)",
    caption = "Cells empty in both the model and the hand results count as matching."
  ) +
  theme_minimal()

print(hand_overlap_plot)

# Stacked bar chart: composition of outcomes per model
hand_outcome_plot <- hand_comparison %>%
  count(model, outcome) %>%
  mutate(
    outcome = factor(outcome, levels = c("extra", "missed", "mismatch", "both empty", "match")),
    model = factor(model, levels = rev(hand_overlap_results$model))   # best model on top
  ) %>%
  ggplot(aes(x = model, y = n, fill = outcome)) +
  geom_col(position = "fill") +
  coord_flip() +
  scale_x_discrete(labels = pretty_model) +
  scale_y_continuous(labels = scales::percent) +
  scale_fill_manual(
    values = c(
      match        = "#3976a8",
      `both empty` = "#9ecae1",
      mismatch     = "#d9534f",
      missed       = "#f0ad4e",
      extra        = "#9e9e9e"
    ),
    breaks = c("match", "both empty", "mismatch", "missed", "extra")
  ) +
  labs(
    title = "Breakdown of comparison with hand-collected results",
    x = "Model",
    y = "Share of cells",
    fill = "Outcome",
    caption = "missed = only in hand results; extra = only in model results."
  ) +
  theme_minimal()

print(hand_outcome_plot)

# --- 5.7 Code tables per model (same layout as the hand table) ---
#     0 = match / both empty, 1 = mismatch, 2 = missed, 3 = extra

outcome_codes <- c(
  "match"      = 0,
  "both empty" = 0,
  "mismatch"   = 1,
  "missed"     = 2,
  "extra"      = 3
)

# One table per model: metadata columns as in the hand table,
# attribute columns filled with the outcome code, same row and column order
hand_code_tables <- hand_comparison %>%
  mutate(code = unname(outcome_codes[outcome])) %>%
  select(model, source_url, attribute, code) %>%
  pivot_wider(names_from = attribute, values_from = code) %>%
  split(.$model) %>%
  map(function(model_codes) {
    results_by_hand_clean %>%
      select(any_of(metadata_columns)) %>%
      left_join(select(model_codes, -model), by = "source_url") %>%
      select(any_of(names(results_by_hand_clean)))
  })

# Make each table available as <model>_hand_codes
iwalk(hand_code_tables, function(code_table, model_name) {
  assign(paste0(model_name, "_hand_codes"), code_table, envir = .GlobalEnv)
})

# --- 5.8 Export ---

save_table(hand_comparison,           "test3_hand_comparison_by_cell")
save_table(hand_overlap_results,      "test3_hand_overlap_by_model")
save_table(hand_overlap_by_attribute, "test3_hand_overlap_by_attribute")
save_table(hand_mismatches,           "test3_hand_mismatches")
iwalk(hand_code_tables, function(code_table, model_name) {
  save_table(code_table, paste0("test3_codes_", model_name))
})

save_plot(hand_overlap_plot, "test3_agreement_with_hand_results")
save_plot(hand_outcome_plot, "test3_outcome_breakdown")


# ==================================================
# 6. Test 4: How well was each variable found?
#    Every single run (not the majority value) is compared with the
#    hand-collected value. Needs section 0 to have been run.
#
#    Cells with a hand value:
#      agreed    : same value (same set of entries for lists)
#      partial   : lists share at least one entry, but are not identical
#      different : model returned something else
#      not found : model returned nothing (incl. companies a run skipped)
#    Cells without a hand value:
#      both empty / extra  -> reported separately, not part of the score
# ==================================================

# --- 6.1 Settings ---

# Variables that are NOT about cocoa trade / producers: add their names here
t4_exclude <- c()

null_strings_t4 <- c("", "null", "none", "na", "n/a", "nan", "-")

# Different spellings of the same thing (lower case, left = replaced by right).
# Extend this after looking at test4_disagreements.csv
synonyms_t4 <- c(
  "ivory coast"              = "c\u00f4te d'ivoire",
  "cote d'ivoire"            = "c\u00f4te d'ivoire",
  "elfenbeink\u00fcste"      = "c\u00f4te d'ivoire",
  "per\u00fa"                = "peru",
  "dominikanische republik"  = "dominican republic",
  "madagaskar"               = "madagascar",
  "bolivien"                 = "bolivia",
  "kolumbien"                = "colombia",
  "yes"                      = "true",
  "ja"                       = "true",
  "no"                       = "false",
  "nein"                     = "false"
)

# --- 6.2 Normalisation (applied identically to runs and hand results) ---

normalize_item_t4 <- function(item) {
  number <- str_remove(item, "\\s*%$")
  if (str_detect(number, "^-?\\d+(\\.\\d+)?$")) {          # "12.0" == "12", "70 %" == "70"
    return(format(as.numeric(number), scientific = FALSE, digits = 15, trim = TRUE))
  }
  if (item %in% names(synonyms_t4)) return(unname(synonyms_t4[item]))
  item
}

normalize_value_t4 <- function(x) {
  map_chr(as.character(x), function(value) {
    if (is.na(value)) return(NA_character_)
    value <- value %>%
      str_remove_all('\\[|\\]|"') %>%
      str_replace_all("\u2019", "'") %>%
      str_to_lower() %>%
      str_squish() %>%
      str_remove_all("(?<=\\d)[,'](?=\\d{3}(?!\\d))") %>%     # 12,500 / 12'500 -> 12500
      str_replace_all("(?<=\\d),(?=\\d{1,2}(?!\\d))", ".")    # 1,5 -> 1.5
    parts <- str_squish(str_split(value, "[,;]")[[1]])
    parts <- str_remove(parts, "\\.$")
    parts <- parts[!parts %in% null_strings_t4]
    if (length(parts) == 0) return(NA_character_)
    paste(sort(unique(map_chr(parts, normalize_item_t4))), collapse = ", ")
  })
}

# --- 6.3 Load runs and hand results (everything as text) ---

runs_t4 <- read_csv(
  file.path(data_folder, "test_2_all.csv"),
  col_types = cols(.default = col_character())
) %>%
  mutate(source_url = normalize_source_url(source_url))

hand_t4 <- read_delim(
  file.path(data_folder, "results_by_hand.csv"),
  col_types = cols(.default = col_character())
) %>%
  mutate(source_url = normalize_source_url(str_squish(source_url)))

t4_columns <- setdiff(
  intersect(names(runs_t4), names(hand_t4)),
  c(metadata_columns, t4_exclude)
)

message("Variables compared: ", paste(t4_columns, collapse = ", "))
message("Only in hand table (check spelling): ",
        paste(setdiff(names(hand_t4), c(names(runs_t4), metadata_columns)), collapse = ", "))
message("URLs in hand table without any run: ",
        paste(setdiff(hand_t4$source_url, runs_t4$source_url), collapse = ", "))

# Each company may appear only once per run and once in the hand table,
# otherwise the counts would be wrong
stopifnot(
  !anyDuplicated(runs_t4[c("model", "run", "source_url")]),
  !anyDuplicated(hand_t4$source_url)
)

runs_long_t4 <- runs_t4 %>%
  select(model, run, source_url, all_of(t4_columns)) %>%
  pivot_longer(all_of(t4_columns), names_to = "attribute", values_to = "value_model_raw") %>%
  mutate(value_model = normalize_value_t4(value_model_raw))

hand_long_t4 <- hand_t4 %>%
  select(source_url, all_of(t4_columns)) %>%
  pivot_longer(all_of(t4_columns), names_to = "attribute", values_to = "value_hand_raw") %>%
  mutate(value_hand = normalize_value_t4(value_hand_raw))

# --- 6.4 Compare every run with the hand value ---

comparison_t4 <- runs_long_t4 %>%
  inner_join(hand_long_t4, by = c("source_url", "attribute")) %>%
  mutate(
    shares_entry = map2_lgl(value_model, value_hand, function(m, h) {
      !is.na(m) && !is.na(h) &&
        length(intersect(str_split(m, ", ")[[1]], str_split(h, ", ")[[1]])) > 0
    }),
    outcome = case_when(
      is.na(value_hand) & is.na(value_model) ~ "both empty",
      is.na(value_hand)                      ~ "extra",
      is.na(value_model)                     ~ "not found",
      value_model == value_hand              ~ "agreed",
      shares_entry                           ~ "partial",
      TRUE                                   ~ "different"
    )
  ) %>%
  select(-shares_entry)

# --- 6.5 Counts per variable ---

summarise_t4 <- function(data) {
  data %>%
    summarise(
      companies_with_hand_data = n_distinct(source_url[!is.na(value_hand)]),
      runs_compared = sum(!is.na(value_hand)),
      agreed        = sum(outcome == "agreed"),
      partial       = sum(outcome == "partial"),
      different     = sum(outcome == "different"),
      not_found     = sum(outcome == "not found"),
      agreed_percentage = if_else(runs_compared > 0, 100 * agreed / runs_compared, NA_real_),
      runs_without_hand_value = sum(is.na(value_hand)),
      extra         = sum(outcome == "extra"),
      .groups = "drop"
    )
}

by_variable_t4 <- comparison_t4 %>%
  group_by(attribute) %>%
  summarise_t4() %>%
  arrange(desc(agreed_percentage))

by_model_variable_t4 <- comparison_t4 %>%
  group_by(model, attribute) %>%
  summarise_t4() %>%
  arrange(attribute, desc(agreed_percentage))

print(by_variable_t4, n = Inf, width = Inf)

# --- 6.6 Plots ---

variable_order_t4 <- by_variable_t4 %>%
  filter(runs_compared > 0) %>%
  arrange(agreed_percentage) %>%
  pull(attribute)

variable_plot_t4 <- comparison_t4 %>%
  filter(!is.na(value_hand)) %>%
  count(attribute, outcome) %>%
  mutate(
    attribute = factor(attribute, levels = variable_order_t4),
    outcome = factor(outcome, levels = c("not found", "different", "partial", "agreed"))
  ) %>%
  ggplot(aes(x = attribute, y = n, fill = outcome)) +
  geom_col(position = "fill") +
  coord_flip() +
  scale_y_continuous(labels = scales::percent) +
  scale_fill_manual(
    values = c(agreed = "#3976a8", partial = "#9ecae1",
               different = "#d9534f", `not found` = "#f0ad4e"),
    breaks = c("agreed", "partial", "different", "not found")
  ) +
  labs(
    title = "How well was each variable found?",
    subtitle = "All runs of all models vs. hand-collected values",
    x = "Variable", y = "Share of runs", fill = "Outcome",
    caption = "Only company-variable cells with a hand-collected value."
  ) +
  theme_minimal()

heatmap_t4 <- by_model_variable_t4 %>%
  filter(runs_compared > 0) %>%
  ggplot(aes(x = model, y = factor(attribute, levels = variable_order_t4),
             fill = agreed_percentage)) +
  geom_tile(color = "white") +
  geom_text(aes(label = sprintf("%.0f%%", agreed_percentage)), size = 3) +
  scale_x_discrete(labels = function(x) str_wrap(pretty_model(x), 12)) +
  scale_fill_gradient(low = "#f7fbff", high = "#6baed6", limits = c(0, 100), name = "%") +
  labs(
    title = "Agreement per variable and model",
    subtitle = "Share of runs that agreed with the hand-collected value",
    x = "Model", y = "Variable"
  ) +
  theme_minimal() +
  theme(panel.grid = element_blank())

print(variable_plot_t4)
print(heatmap_t4)

# --- 6.7 Export ---

save_table(comparison_t4,        "test4_runs_vs_hand_by_cell")
save_table(by_variable_t4,       "test4_by_variable")
save_table(by_model_variable_t4, "test4_by_model_and_variable")
save_table(
  comparison_t4 %>%
    filter(outcome %in% c("partial", "different")) %>%
    count(attribute, source_url, value_hand, value_model, name = "n_runs") %>%
    arrange(attribute, source_url, desc(n_runs)),
  "test4_disagreements"
)

plot_height_t4 <- max(5, 0.35 * length(variable_order_t4) + 2)
save_plot(variable_plot_t4, "test4_by_variable", width = 9, height = plot_height_t4)
save_plot(heatmap_t4, "test4_by_model_and_variable", width = 10, height = plot_height_t4)
