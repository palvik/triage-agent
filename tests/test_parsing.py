from triage.diff import parse_diff
from triage.grouping import normalize_message
from triage.stacktrace import parse_frames

TRACE = """java.lang.IllegalStateException: boom
\tat java.base/java.util.zip.GZIPInputStream.<init>(GZIPInputStream.java:81)
\tat com.github.tomakehurst.wiremock.common.entity.Entity.lambda$getData$2(Entity.java:120)
\tat jdk.proxy2/jdk.proxy2.$Proxy5.call(Unknown Source)
\tat java.base/jdk.internal.reflect.NativeMethodAccessorImpl.invoke0(Native Method)
\t... 3 more
Caused by: java.io.IOException: inner
\tat org.wiremock.webhooks.Webhooks.send(Webhooks.java:42)
"""


def test_parse_frames_handles_modules_lambdas_and_causes():
    frames = parse_frames(TRACE)
    assert [f.method for f in frames] == ["<init>", "lambda$getData$2", "call", "invoke0", "send"]
    assert frames[0].cls == "java.util.zip.GZIPInputStream" and frames[0].line == 81
    assert frames[1].source_path == "com/github/tomakehurst/wiremock/common/entity/Entity.java"
    assert frames[2].file is None and frames[3].file is None
    assert [f.section for f in frames] == [0, 0, 0, 0, 1]
    assert frames[1].is_wiremock() and frames[4].is_wiremock() and not frames[0].is_wiremock()


DIFF = """diff --git a/src/A.java b/src/A.java
index 111..222 100644
--- a/src/A.java
+++ b/src/A.java
@@ -10,3 +10,2 @@ class A {
 keep
--- removed line that looks like a header
+++ added line that looks like a header
-gone
@@ -40 +39 @@
-x
+y
\\ No newline at end of file
diff --git a/src/Old.java b/src/Old.java
deleted file mode 100644
--- a/src/Old.java
+++ /dev/null
@@ -1,2 +0,0 @@
-a
-b
"""


def test_parse_diff_counts_body_lines_and_handles_deleted_files():
    hunks = parse_diff(DIFF)
    assert [h.id for h in hunks] == ["src/A.java@@-10,3+10,2", "src/A.java@@-40,1+39,1", "src/Old.java@@-1,2+0,0"]
    first = hunks[0]
    assert first.header == "class A {"
    assert first.lines[1] == "--- removed line that looks like a header"
    assert len(first.lines) == 4
    assert first.contains_new_line(10) and first.contains_new_line(11) and not first.contains_new_line(12)
    assert hunks[1].lines[-1].startswith("\\")


def test_normalize_message_replaces_volatile_parts():
    msg = (
        "Expected: is \"a\" but was \"<a href=\\\"x\\\">\" at http://localhost:57178/p "
        "in C:\\tmp\\run\\x.json id 123e4567-e89b-12d3-a456-426614174000 after 10 seconds, didn't stop"
    )
    assert normalize_message(msg) == (
        "Expected: is <str> but was <str> at <url> in <path> id <uuid> after <n> seconds, didn't stop"
    )
