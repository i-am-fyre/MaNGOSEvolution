"""MaNGOS Three (4.3.4) -> MaNGOS Four (5.4.8). Not written yet.

Known differences (from the schemas and src/game/Object/UpdateFields.h of both cores):

* item_instance.data 74 -> 69 values; the bag layout is reordered (slots before NUM_SLOTS),
  bags 148 -> 142
* characters.exploredZones 156 -> 200 values
* talents were redesigned again: reset talents
* group_member.roles removed
"""

STEP = None
