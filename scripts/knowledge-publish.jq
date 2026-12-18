# Input is model output. Allow only explicit fields and paths to regular Git blobs.
def require($ok; $message): if $ok then . else error($message) end;
def line($max):
  type == "string" and length <= $max and test("\\S") and
  (test("[[:cntrl:]]") | not);
def labels: type == "array" and length <= 64 and all(.[]; line(160));
def source:
  line(512) and test("^[A-Za-z0-9._+@ /-]+$") and
  (test("(^|/)([.]env($|[.])|[.]git/|[.]ssh/|credentials($|[.])|id_rsa($|[.]))|[.](pem|key|p12|pfx)$"; "i") | not);

require(length == 1; "expected one JSON object") | .[0] |
require(.project == $project and .commit == $head; "project or commit mismatch") |
require((.topics | type == "array" and length >= 3 and length <= 32); "expected 3 to 32 topics") |
require(all(.topics[];
  (.id | line(96) and test("^(architecture|features|testing|integrations|decisions|troubleshooting)/[a-z0-9][a-z0-9-]*$")) and
  (.title | line(150) and (test("[][]")|not)) and
  (.tags | labels and length > 0) and (.symbols | labels) and
  (.sources | type == "array" and length > 0 and length <= 64 and all(.[]; source)) and
  (.body | type == "string" and test("\\S") and length <= 8000 and (contains("\u0000")|not))
); "invalid topic, metadata or source path") |
require((.topics | map(.id) | unique | length) == (.topics | length); "duplicate topic") |
require(any(.topics[]; .id == "architecture/overview") and
        any(.topics[]; .id == "testing/strategy") and
        any(.topics[]; .id | startswith("features/")); "missing overview, feature or testing strategy") |
require((tostring | test("-----BEGIN [A-Z ]*PRIVATE KEY-----|github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|https?://[^/ ]+:[^/ ]+@"; "i") | not);
        "possible credential in output") |
{schema_version: 1, project: $project, commit: $head,
 topics: [.topics[] | {id,title,tags,sources,symbols,body}]}
