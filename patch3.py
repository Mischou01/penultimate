import sys

def patch_file():
    # Restore text_box_item.py
    with open('src/core/text_box_item.py', 'r') as f:
        content = f.read()
    
    import re
    # Remove all print statements I added
    content = re.sub(r"        if event and event\.key\(\) == Qt\.Key\.Key_Tab:\n            print\('KEYPRESS EVENT RECEIVED TAB!'\)\n", "", content)
    content = re.sub(r"            print\(f'TAB PRESS.*?\)\n", "", content)
    
    with open('src/core/text_box_item.py', 'w') as f:
        f.write(content)

patch_file()
