from app.ingestion.diff_parser import parse_unified_diff


def test_modified_file_preserves_new_line_numbers() -> None:
    diff = """diff --git a/app.py b/app.py
index 1111111..2222222 100644
--- a/app.py
+++ b/app.py
@@ -1,2 +1,3 @@
 print("a")
+print("b")
 print("c")
"""
    files = parse_unified_diff(diff)
    assert len(files) == 1
    assert files[0].path == "app.py"
    assert files[0].status == "modified"
    assert files[0].hunks[0].new_start == 1
    assert files[0].hunks[0].new_count == 3


def test_added_modified_deleted_and_renamed_files() -> None:
    diff = """diff --git a/a.py b/a.py
new file mode 100644
--- /dev/null
+++ b/a.py
@@ -0,0 +1 @@
+x
diff --git a/b.py b/b.py
--- a/b.py
+++ b/b.py
@@ -1 +1 @@
-x
+y
diff --git a/c.py b/c.py
deleted file mode 100644
--- a/c.py
+++ /dev/null
@@ -1 +0,0 @@
-x
diff --git a/old.py b/new.py
similarity index 100%
rename from old.py
rename to new.py
"""
    files = parse_unified_diff(diff)
    assert [item.status for item in files] == ["added", "modified", "deleted", "renamed"]
    assert files[-1].path == "new.py"
    assert files[-1].old_path == "old.py"


def test_binary_and_lock_files_are_skipped() -> None:
    diff = """diff --git a/image.png b/image.png
GIT binary patch
literal 10
diff --git a/package-lock.json b/package-lock.json
--- a/package-lock.json
+++ b/package-lock.json
@@ -1 +1 @@
-old
+new
"""
    assert parse_unified_diff(diff) == []


def test_generated_files_are_skipped() -> None:
    diff = """diff --git a/dist/bundle.min.js b/dist/bundle.min.js
--- a/dist/bundle.min.js
+++ b/dist/bundle.min.js
@@ -1 +1 @@
-old
+new
"""
    assert parse_unified_diff(diff) == []
