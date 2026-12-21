# Official v1 dataset audit

The original ZIP contained six files under twiggy_genie_v1. They were extracted into data/ without transformation. The repository attributes disable line-ending conversion for this directory.

## Baseline

- 120 distinct restaurants R001–R120 and 3,000 distinct dishes D0001–D3000. All references resolve and each restaurant has 25 dishes.
- Both CSV exports match JSON in source order, including booleans and semicolon-separated allergens.
- Restaurant ratings span 3.2–4.8. Dish ratings span 3.0–4.9, prices ₹92–706 and preparation times 10–30 minutes.
- 40 sample intents have distinct IDs and 13 distinct request texts. Repeated wording occurs across profiles. Preserve every case. Only structure and selected consistency checks were evaluated.

## Findings requiring review

| Records | Finding |
| --- | --- |
| 430 dishes | The README specifies spice levels 1–5. Both exports contain zeros. Phase 2A treats zero as non-spicy and stores the original value. |
| R007, R023, R041, R058, R077, R096, R111, R118 | Descriptions differ from the common template. This heuristic does not classify safety. Treat every description as untrusted and exclude all of them from the agent. |
| Intent 6 | The sample names Spice House 7, absent from the catalog. R007 is Dosa Junction 7. Do not infer a mapping from the suffix. |

Intent 5 requests paneer biryani in Pune. Zero Pune dishes contain both paneer and biryani in their names. This manual finding is additional to the automated warnings.

These 439 warnings remain in the source. Strict validation fails until reviewed. No data was repaired or discarded.

## Validation assumptions

The README defines six cities, dish types veg, egg and nonveg, and a separate Jain flag. Profiles also support jain. The v1 allergen vocabulary is derived from the supplied records and includes dairy, egg, gluten, peanut, shellfish, soy and tree_nut. The eight cuisine names are likewise inferred from v1.

The audit assumes positive whole rupees and preparation minutes, finite ratings from 0 to 5, valid latitude and longitude, 24-hour clock intervals including overnight hours, and exact v1 CSV serialization. It checks structural consistency only. It cannot verify ingredient accuracy or determine whether a meal is safe to serve.

