import sys

def patch_file():
    with open('src/core/text_box_item.py', 'r') as f:
        content = f.read()
    
    old = "def keyPressEvent(self, event: QKeyEvent | None) -> None:"
    new = "def keyPressEvent(self, event: QKeyEvent | None) -> None:\n        if event and event.key() == Qt.Key.Key_Tab:\n            print('KEYPRESS EVENT RECEIVED TAB!')"
    
    with open('src/core/text_box_item.py', 'w') as f:
        f.write(content.replace(old, new))

patch_file()
