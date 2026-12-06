"""MaNGOS Two (3.3.5a) -> MaNGOS Three (4.3.4). Not written yet.

Known differences (from the schemas and src/game/Object/UpdateFields.h of both cores):

* object header grows from 6 to 8 values (OBJECT_FIELD_DATA); item_instance.data 64 -> 74
  values (15 enchantment slots); bags 138 -> 148
* money columns become bigint; honor and arena points move to character_currencies
* ammo removed (characters.ammoId); characters.exploredZones 128 -> 156 values;
  characters.knownTitles 6 -> 8 values
* talent trees were redesigned: reset talents
"""

STEP = None
