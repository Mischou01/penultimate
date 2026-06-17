import sys

file_path = "src/ui/main_window.py"
with open(file_path, "r") as f:
    content = f.read()

content = content.replace("self.setFixedWidth(12)", "self.setFixedWidth(16)")

with open(file_path, "w") as f:
    f.write(content)
print("Updated strip width.")
