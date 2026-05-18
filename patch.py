import sys
import time

def patch_file():
    with open('src/core/text_box_item.py', 'r') as f:
        content = f.read()
    
    old = "quick_repeat = (now - self._last_tab_keypress_monotonic) <= 0.45"
    new = "quick_repeat = (now - self._last_tab_keypress_monotonic) <= 0.45\n            print(f'TAB PRESS: now={now}, last={self._last_tab_keypress_monotonic}, diff={now - self._last_tab_keypress_monotonic}, quick={quick_repeat}')"
    
    with open('src/core/text_box_item.py', 'w') as f:
        f.write(content.replace(old, new))

patch_file()
