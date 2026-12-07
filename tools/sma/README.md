# SMA profiles from the manufacturer's register lists

The profiles of the plugin `sma` are not written by hand. Three files of ours and one tool make
them:

- `catalog.yaml`: our name for every register the profiles read, with its object name, type and
  data format. The type decides the marker for "no value", the format the divisor.
- `selection/<profile>.yaml`: for one family the list file, the device types (register 30053),
  the values, the plausibility limits and the roles of the energy balance.
- `read_list.py` and `build_profile.py`: read the HTML list and write
  `src/confluxius/integrations/sma/profiles/<profile>.yaml`.

## Build

Put the register lists of SMA (the HTML files "Parameters and Measured Values" of a product,
with a column for the SMA Modbus register address) into `herstellerdoku/sma/` under the names
the selections give under `list`. The folder is ignored by Git: the lists are the
manufacturer's, do not commit them or text from them.

```
python tools/sma/build_profile.py                                    # all families
python tools/sma/build_profile.py tools/sma/selection/sunny_boy.yaml # one family
```

The build refuses a selection that does not fit its list: a register that is not there, another
object name, type or format than the catalog's, a register that is not read only, or one that a
list with unit ids does not offer under unit id 3. Look at the list and correct the catalog or
the selection; do not loosen a check.

It also keeps every read of a whole group at five values or fewer (`no_read_together`).

## Add a family

1. Copy the most similar selection, name the list, the device types and the model.
2. Select only values the list has; give every value with a unit its limits.
3. Build, add the family to the tables of `tests/unit/test_sma_profiles.py`, the guide
   (`docs/admin/geraet-einrichten.md`) and, if needed, new names to `catalog.yaml` and both
   locale files of the plugin.

The profiles stay `unverified` until a person has compared them with a device.
