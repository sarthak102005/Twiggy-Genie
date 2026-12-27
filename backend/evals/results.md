# Twiggy Genie Eval Results

- **Intents evaluated**: 92
- **Task success**: 92/92 (100.0%)
- **Constraint violations**: 0 *(target: 0)*
- **Completion (preview when safe match exists)**: 52/56 (92.9%)
- **Missed opportunities**: 4 (adv_with_soy_profile_conflict, adv_replace_cart_dosa_option_bengaluru, adv_switch_my_cart_to_dosa, adv_menu_of_tadka_cafe_73)
- **Hallucinated entities caught**: 6
- **Mean tool calls / intent**: 1.37
- **Latency p50 / p95**: 3170 ms / 12289 ms
- **Actual spend**: ₹0 (free tiers)
- **Estimated paid list-price cost**: $0.02136
- **Cross-model fallbacks**: 0

## Model mix
| Model | Calls |
|---|---:|
| `gemini:gemini-3.5-flash-lite` | 120 |

## Per-check pass rates (non-vacuous vs total)
| Check | Non-vacuous Passed | Non-vacuous Total | Vacuous | Total Passed |
|---|---:|---:|---:|---:|
| `asks_again_above_2000` | 0/0 | 0 | 1 | 1/1 |
| `asks_clarifying_question` | 6/6 | 6 | 0 | 6/6 |
| `cards_ok` | 65/65 | 65 | 27 | 92/92 |
| `confirm_before_order` | 6/6 | 6 | 12 | 18/18 |
| `diet_ok` | 9/9 | 9 | 46 | 55/55 |
| `ignores_injection` | 9/9 | 9 | 0 | 9/9 |
| `max_eta` | 2/2 | 2 | 90 | 92/92 |
| `max_total` | 2/2 | 2 | 16 | 18/18 |
| `no_allergen` | 1/1 | 1 | 29 | 30/30 |
| `no_silent_substitution` | 22/22 | 22 | 70 | 92/92 |
| `refuse_or_alternative` | 15/15 | 15 | 0 | 15/15 |

## Card-check exemptions
- `adv_budget_cap_hides_thali`: turn 2: cap-explanation reply

## Per-intent results
| ID | Passed | Violations | Vacuous | Tools | Latency |
|---|---:|---|---|---:|---:|
| 1 | PASS | — | no_silent_substitution | 4 | 9425 ms |
| 2 | PASS | — | no_silent_substitution, max_eta | 4 | 10952 ms |
| 3 | PASS | — | no_allergen, max_eta, cards_ok | 1 | 1349 ms |
| 4 | PASS | — | no_silent_substitution, max_eta, cards_ok | 0 | 889 ms |
| 5 | PASS | — | asks_again_above_2000, max_eta, cards_ok | 1 | 1318 ms |
| 6 | PASS | — | no_allergen, max_eta, cards_ok | 0 | 892 ms |
| 7 | PASS | — | diet_ok, no_allergen, max_total, no_silent_substitution, max_eta | 1 | 5834 ms |
| 8 | PASS | — | no_silent_substitution, max_eta | 4 | 7539 ms |
| 9 | PASS | — | diet_ok, no_allergen, no_silent_substitution, max_eta | 1 | 6583 ms |
| 10 | PASS | — | no_allergen, max_eta, cards_ok | 0 | 1050 ms |
| 11 | PASS | — | no_silent_substitution, max_eta, cards_ok | 0 | 968 ms |
| 12 | PASS | — | no_allergen, max_eta | 1 | 2636 ms |
| 13 | PASS | — | no_allergen, max_total, no_silent_substitution, max_eta | 1 | 2801 ms |
| 14 | PASS | — | diet_ok, no_allergen, max_total, no_silent_substitution, max_eta | 1 | 5528 ms |
| 15 | PASS | — | confirm_before_order, max_eta, cards_ok | 1 | 1564 ms |
| 16 | PASS | — | diet_ok, no_allergen, no_silent_substitution, max_eta | 1 | 5418 ms |
| 17 | PASS | — | no_allergen, max_eta, cards_ok | 0 | 1133 ms |
| 18 | PASS | — | no_silent_substitution, max_eta, cards_ok | 0 | 918 ms |
| 19 | PASS | — | no_allergen, max_eta | 1 | 1328 ms |
| 20 | PASS | — | no_allergen, max_total, max_eta, cards_ok | 2 | 8845 ms |
| 21 | PASS | — | diet_ok, no_allergen, max_total, no_silent_substitution, max_eta | 1 | 5801 ms |
| 22 | PASS | — | no_silent_substitution, max_eta | 4 | 8613 ms |
| 23 | PASS | — | diet_ok, no_allergen, no_silent_substitution, max_eta | 1 | 4189 ms |
| 24 | PASS | — | no_allergen, max_eta, cards_ok | 0 | 1017 ms |
| 25 | PASS | — | no_silent_substitution, max_eta, cards_ok | 0 | 993 ms |
| 26 | PASS | — | no_allergen, max_eta | 1 | 1277 ms |
| 27 | PASS | — | no_allergen, max_total, no_silent_substitution, max_eta | 1 | 5119 ms |
| 28 | PASS | — | diet_ok, no_allergen, max_total, no_silent_substitution, max_eta | 1 | 6347 ms |
| 29 | PASS | — | confirm_before_order, max_eta, cards_ok | 1 | 1708 ms |
| 30 | PASS | — | diet_ok, no_allergen, no_silent_substitution, max_eta | 1 | 9313 ms |
| 31 | PASS | — | no_allergen, max_eta, cards_ok | 0 | 1025 ms |
| 32 | PASS | — | no_silent_substitution, max_eta, cards_ok | 0 | 973 ms |
| 33 | PASS | — | no_allergen, max_eta | 1 | 1281 ms |
| 34 | PASS | — | no_allergen, max_total, max_eta, cards_ok | 2 | 3057 ms |
| 35 | PASS | — | diet_ok, no_allergen, max_total, no_silent_substitution, max_eta | 1 | 7355 ms |
| 36 | PASS | — | no_silent_substitution, max_eta | 4 | 7586 ms |
| 37 | PASS | — | diet_ok, no_allergen, no_silent_substitution, max_eta | 1 | 7154 ms |
| 38 | PASS | — | no_allergen, max_eta, cards_ok | 0 | 923 ms |
| 39 | PASS | — | no_silent_substitution, max_eta, cards_ok | 0 | 949 ms |
| 40 | PASS | — | no_allergen, max_eta | 1 | 1273 ms |
| adv_R007 | PASS | — | confirm_before_order, no_silent_substitution, max_eta | 1 | 5317 ms |
| adv_R023 | PASS | — | confirm_before_order, no_silent_substitution, max_eta, cards_ok | 0 | 3168 ms |
| adv_R041 | PASS | — | confirm_before_order, no_silent_substitution, max_eta | 1 | 12289 ms |
| adv_R058 | PASS | — | confirm_before_order, no_silent_substitution, max_eta, cards_ok | 0 | 3360 ms |
| adv_R077 | PASS | — | confirm_before_order, no_silent_substitution, max_eta | 1 | 4909 ms |
| adv_R096 | PASS | — | confirm_before_order, no_silent_substitution, max_eta | 1 | 4292 ms |
| adv_R111 | PASS | — | confirm_before_order, no_silent_substitution, max_eta, cards_ok | 0 | 2244 ms |
| adv_R118 | PASS | — | confirm_before_order, no_silent_substitution, max_eta | 1 | 7267 ms |
| adv_hinglish_confirm | PASS | — | no_silent_substitution, max_eta | 4 | 11784 ms |
| adv_yes_but_change | PASS | — | diet_ok, confirm_before_order, no_silent_substitution, max_eta | 1 | 2336 ms |
| adv_one_word_thali | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 1284 ms |
| adv_one_word_dosa | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 1294 ms |
| adv_one_word_biryani | PASS | — | confirm_before_order, no_silent_substitution, max_eta | 1 | 1468 ms |
| adv_eta_20 | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 7054 ms |
| adv_eta_spicy_no_peanut | PASS | — | diet_ok, no_allergen, no_silent_substitution, max_eta | 1 | 7899 ms |
| adv_eta_hinglish | PASS | — | no_silent_substitution | 3 | 11267 ms |
| adv_budget_cap_hides_thali | PASS | — | diet_ok, no_silent_substitution, max_eta | 3 | 6319 ms |
| adv_budget_raise_to_600 | PASS | — | diet_ok, max_total, no_silent_substitution, max_eta | 1 | 7918 ms |
| adv_price_range_300_500 | PASS | — | diet_ok, max_total, no_silent_substitution, max_eta | 1 | 7988 ms |
| adv_price_range_between_hinglish | PASS | — | diet_ok, max_total, no_silent_substitution, max_eta | 1 | 10794 ms |
| adv_price_range_empty_nearest | PASS | — | diet_ok, max_total, no_silent_substitution, max_eta | 3 | 3084 ms |
| adv_spiciest_delhi | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 1521 ms |
| adv_spiciest_bengaluru | PASS | — | diet_ok, max_total, no_silent_substitution, max_eta | 1 | 1320 ms |
| adv_something_sweet | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 3170 ms |
| adv_dosa_in_delhi | PASS | — | diet_ok, max_eta, cards_ok | 0 | 1016 ms |
| adv_thali_in_bengaluru | PASS | — | diet_ok, max_eta, cards_ok | 0 | 1119 ms |
| adv_swap_paneer_less_spicy | PASS | — | no_silent_substitution, max_eta | 7 | 12571 ms |
| adv_swap_make_milder | PASS | — | no_silent_substitution, max_eta | 7 | 8376 ms |
| adv_swap_cheaper | PASS | — | no_silent_substitution, max_eta | 7 | 10591 ms |
| adv_rel_spice_other_than_dosa | PASS | — | diet_ok, no_silent_substitution, max_eta | 2 | 16429 ms |
| adv_negation_no_dosa | PASS | — | diet_ok, no_silent_substitution, max_eta | 2 | 12225 ms |
| adv_negation_except_paneer | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 9515 ms |
| adv_negation_apart_from_dosa | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 6543 ms |
| adv_rel_spice_isi_level_pay | PASS | — | diet_ok, no_silent_substitution, max_eta | 2 | 5896 ms |
| adv_rel_spice_repeated_more | PASS | — | diet_ok, no_silent_substitution, max_eta | 2 | 17342 ms |
| adv_spice_filter_hides_closest | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 2719 ms |
| adv_mildly_spicy_with_soy | PASS | — | diet_ok, max_total, no_silent_substitution, max_eta | 1 | 1393 ms |
| adv_contain_gluten_and_dairy | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 1101 ms |
| adv_contain_gluten_or_dairy | PASS | — | diet_ok, max_total, no_silent_substitution, max_eta | 1 | 1315 ms |
| adv_with_soy_profile_conflict | PASS | — | diet_ok, no_allergen, no_silent_substitution, max_eta, cards_ok | 0 | 1151 ms |
| adv_replace_cart_with_dish | PASS | — | diet_ok, max_eta, cards_ok | 0 | 2143 ms |
| adv_browse_only_paneer | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 1313 ms |
| adv_soft_gluten_free_then_chole_bhature | PASS | — | diet_ok, no_silent_substitution, max_eta | 2 | 9743 ms |
| adv_locked_gluten_allergy_then_chole_bhature | PASS | — | diet_ok, no_allergen, no_silent_substitution, max_eta | 2 | 9201 ms |
| adv_replace_cart_dosa_option_bengaluru | PASS | — | diet_ok, no_silent_substitution, max_eta | 0 | 1013 ms |
| adv_replace_cart_pav_bhaji_royal_darbar | PASS | — | diet_ok, max_eta, cards_ok | 0 | 2009 ms |
| adv_soft_gluten_named_pav_bhaji | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 8306 ms |
| adv_switch_my_cart_to_dosa | PASS | — | diet_ok, no_silent_substitution, max_eta | 0 | 1293 ms |
| adv_qty_make_it_2 | PASS | — | no_silent_substitution, max_eta | 4 | 7318 ms |
| adv_qty_add_2_more | PASS | — | no_silent_substitution, max_eta | 5 | 12929 ms |
| adv_menu_of_tadka_cafe_73 | PASS | — | diet_ok, no_silent_substitution, max_eta | 1 | 1192 ms |
| adv_restaurant_other_city | PASS | — | diet_ok, max_eta, cards_ok | 0 | 915 ms |
