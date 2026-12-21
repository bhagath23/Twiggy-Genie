# Catalogue API

All three GET routes require a bearer token. Use Swagger at http://127.0.0.1:8010/docs and paste the evaluation token into Authorize.

| Route | Response |
| --- | --- |
| /api/restaurants | restaurants with all matching dishes, and total matching restaurant count before pagination |
| /api/restaurants/{id} | ID, name, city, cuisine, rating and is_open for any known restaurant |
| /api/restaurants/{id}/menu | restaurant summary with a page of eligible dishes |

Unknown IDs return 404. Closed restaurants return an empty eligible menu. Search follows the original is_open flag. A known restaurant outside the selected city also has an empty eligible menu.

Search and menu accept city (defaults to profile), restaurant_name, dish_name and cuisine (literal case-insensitive substring), diet, repeated excluded_allergens, min_price, max_price, max_budget, quantity, min_restaurant_rating, min_dish_rating, min_spice, max_spice and max_eta. Bounds are inclusive. Unknown fields and allergens return 422. Diet and allergen filters can only further restrict the profile.

All money fields represent integer INR. Each match includes total_price for the requested quantity. The profile budget applies unless max_budget is supplied. A higher maximum sets budget_increase_requires_approval on the result. The request has no checkout or profile side effects.

Sort by id (default), price or eta ascending, or rating descending. Restaurants use their cheapest or quickest eligible dish for price or ETA ranking and their own rating for rating ranking. Dish rating determines menu rating order. Ties use the original ID ascending. Limit defaults to 25 and accepts 1–50. Offset accepts 0–10000. Search pages restaurants and menu pages dishes.

ETA simulates prep_minutes plus ceil(Haversine kilometres × ROAD_DISTANCE_MULTIPLIER × 60 / DELIVERY_SPEED_KMH). Defaults are 1.2 and 25 km/h. Every ETA is simulated. eta_estimated indicates use of city reference coordinates. Even with an explicit city filter, the origin for distance remains the authenticated profile's coordinates.

```powershell
$base = 'http://127.0.0.1:8010'
$profile = '{"city":"Bengaluru","diet":"veg","budget":500,"allergens":["peanuts"]}'
$token = (Invoke-RestMethod "$base/api/eval/token" -Method Post -ContentType application/json -Body $profile).token
$headers = @{Authorization="Bearer $token"}
$page = Invoke-RestMethod "$base/api/restaurants?sort=eta&limit=1" -Headers $headers
$id = $page.restaurants[0].id
Invoke-RestMethod "$base/api/restaurants/$id" -Headers $headers
Invoke-RestMethod "$base/api/restaurants/$id/menu?max_eta=40&excluded_allergens=soy" -Headers $headers
```
