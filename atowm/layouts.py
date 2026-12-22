"""Map XKB layout descriptions to short codes. Sway only reports the descriptions."""

import json
import sys
from xml.etree import ElementTree

codes = {}
for layout in ElementTree.parse(sys.argv[1]).findall("layoutList/layout"):
    code = layout.findtext("configItem/name", "").upper()
    if 1 < len(code) <= 3:
        codes.update((text, code) for item in layout.iter("description") if (text := item.text))
json.dump(codes, sys.stdout, ensure_ascii=False)
