# Office partition addendum

Open `issued.dxf` and `addendum.dxf` in a CAD viewer or upload each to your local CAD browser. Both plans use feet in model space. The project authored these two synthetic drawings as an offline installation example. They are distributed under the Apache License 2.0 included in this bundle.

The issued office is a 30 by 20 ft rectangle with two outlet block placements. The addendum runs a partition from (12, 0) to (12, 20) and adds an outlet at (12.5, 10). The perimeter stays at 100 ft. The two new rooms measure 240 and 360 square feet, preserving the original 600 square feet of total floor area.

| Scope | Issued | Addendum | Change |
| --- | ---: | ---: | ---: |
| EXTERIOR | 100 ft | 100 ft | 0 ft |
| PARTITIONS | 0 ft | 20 ft | +20 ft |
| OUTLET | 2 ea | 3 ea | +1 ea |
| Enclosed area at elevation 0 ft | 600 sq ft | 600 sq ft | 0 sq ft |

From the extracted directory, use the installed CLI to reproduce the measurement and record a review.

```sh
cad-analyze compare-takeoff issued.dxf addendum.dxf --unit ft
cad-analyze compare-takeoff issued.dxf addendum.dxf --unit ft --output measured.json
cad-analyze review-takeoff schedule.json --row 9581978c280f
cad-analyze review-takeoff schedule.json --row 9581978c280f --accept --reviewer "Example reviewer" --save reviewed.json
cad-analyze review-takeoff reviewed.json --verify --before issued.dxf --after addendum.dxf --csv-file verified.csv
```

The schedule contains both source hashes and the handles of the contributing entities. With the optional drawing extra installed, export the partition row on both source views.

```sh
cad-analyze review-takeoff reviewed.json --row 9581978c280f --before issued.dxf --after addendum.dxf --pdf partition.pdf
```
