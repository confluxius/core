# Growatt profiles from the manufacturer's table

The profiles of the plugin `growatt` are not written by hand. Three small tools do it, so that a
family with hundreds of registers has the same check as the first one.

1. `extract_v139.py PDF` reads the table of the input registers from the PDF of the Growatt
   Modbus RTU protocol (V1.39) and writes it to `tools/growatt/work/v139_input.json`.
   Needs `pip install pypdf` (this tool only; the platform does not). It drops foot-note rows that
   are numbered like the table and names the addresses that more than one row claims; the build
   refuses a selected register with such a duplicate.
   For the off-grid inverters (SPF) there is a second document with another layout of the table;
   `extract_spf.py PDF` reads it into `tools/growatt/work/spf_input.json`, and `build_profile.py
   selection/spf.yaml --table tools/growatt/work/spf_input.json` builds from it.
2. `build_profile.py selection/<family>.yaml` joins our selection (which registers become which
   entities, with which class, unit, limits and status texts) with that table and writes
   `src/confluxius/integrations/growatt/profiles/<family>.yaml`. It refuses a selection that
   does not fit the table: another unit, another factor, a register that is not there, a name
   of the variable that is another one (an address off by one), or a 32-bit value whose second
   half is missing.
3. `compare_community.py PROFILE.yaml COMMUNITY.py` compares the profile with the register
   list of the same family in the community project Growatt_ModbusTCP (MIT), read as data. A
   second source that agrees is the check against a typo. It does not make a profile verified:
   the profiles stay `unverified` until a person has compared them with a device; then the
   selection says `verification: field_tested` (with a comment on the device) and the build
   carries it into the profile.

Holding registers. The extractor reads the input table only. A selected point with
`table: holding` is checked against `holding_v139.yaml` instead, a short list copied by hand from
the table of the holding registers (address, name, whether it may be written, its range, unit).
Only registers a selection uses are listed. A holding point that is not in the list, has another
name or unit, asks for `write:` on a register that is read only, or has write limits outside the
range of the table breaks the build; `write:` itself is taken over unchanged. An input register
can never be written. Today the list holds the power limit (holding 3, "Active P Rate").

Two rules of the devices that a selection must keep: the off-grid inverters (SPF) reset when a
register from 30000 is read (the profile `spf` never goes near it, and a test says so), and the
document of the SPF allows at most 45 registers per read, within one multiple of 45 (the
selection says so with `no_read_together`, and a test plans the reads of the real profile).

The PDF, the table and the community file stay out of the repository (`tools/growatt/work/` is in
`.gitignore`). What is committed is our own: the selection, the profile built from it and these
tools. The manufacturer's document is copyrighted; do not copy its text into the repository.
