import sys

file_path = "src/core/text_box_item.py"
with open(file_path, "r") as f:
    content = f.read()

old_code = """        cleaned_html = re.sub(
            r"color\s*:\s*(?:#[0-9a-fA-F]{3,8}|rgba?\([^)]+\))\s*;?", "", text_box.html
        )
        self._auto_text_color = "color:" not in cleaned_html.lower()
        self._latex_capture_start_pos: int | None = None
        self.setHtml(cleaned_html)"""

new_code = """        self._auto_text_color = "color:" not in text_box.html.lower()
        self._latex_capture_start_pos: int | None = None
        self.setHtml(text_box.html)"""

if old_code in content:
    content = content.replace(old_code, new_code)
    with open(file_path, "w") as f:
        f.write(content)
    print("Replaced text_box_item.py code.")
else:
    print("Code not found in text_box_item.py.")
