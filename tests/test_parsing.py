from triage.diff import parse_diff
from triage.grouping import normalize_message
from triage.stacktrace import parse_frames, shorten_trace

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


def test_shorten_trace_stops_at_the_test_frame():
    trace = ("java.util.zip.ZipException: Not in GZIP format\r\n"
             "\tat java.base/java.util.zip.GZIPInputStream.<init>(GZIPInputStream.java:81)\r\n"
             "\tat com.example.Gzip.read(Gzip.java:10)\r\n"
             "\tat com.example.GzipTest$Nested.reads(GzipTest.java:20)\r\n"
             "\tat java.base/java.lang.reflect.Method.invoke(Method.java:580)\r\n"
             "\tat org.junit.Runner.run(Runner.java:1)\r\n"
             "Caused by: java.io.EOFException\r\n"
             "\tat com.example.Gzip.header(Gzip.java:3)\r\n"
             "\t... 5 more\r\n")
    short = shorten_trace(trace, "com.example.GzipTest$Nested")
    assert short.splitlines() == [
        "java.util.zip.ZipException: Not in GZIP format",
        "\tat java.base/java.util.zip.GZIPInputStream.<init>(GZIPInputStream.java:81)",
        "\tat com.example.Gzip.read(Gzip.java:10)",
        "\tat com.example.GzipTest$Nested.reads(GzipTest.java:20)",
        "\t... 2 more",
        "Caused by: java.io.EOFException",
        "\tat com.example.Gzip.header(Gzip.java:3)",
    ]


def test_shorten_trace_cuts_long_messages_and_frame_lists():
    trace = "java.lang.AssertionError: \n" + "x" * 1000 + "\n" + "\n".join(
        f"\tat com.example.Deep.m{i}(Deep.java:{i})" for i in range(30))
    short = shorten_trace(trace, "com.example.SomeTest", max_frames=5).splitlines()
    assert short[1] == "x" * 300 + " ... (cut)"
    assert len(short) == 2 + 5 + 1 and short[-1] == "\t... 25 more"
    many = shorten_trace("\n".join(f"line {i}" for i in range(15)), max_header_lines=3).splitlines()
    assert many == ["line 0", "line 1", "line 2", "... (message cut)"]
