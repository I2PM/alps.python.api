# Changelog

## 1.1.1 (unreleased)

- Fix: saving with links in both directions (the default) now also writes the reverse of a link's super-property,
  as alps.java.api does: `s containsBehavior b` also gives `b belongsTo s`, `x hasSender s` also gives
  `s hasMessageExchange x`. Files saved by 1.1.0 lacked these statements (reading was not affected). Found by the
  conformance suite.
- SiSi model check, as in alps-sisi: `sisi.model_check(model, options)` with `ModelCheckOptions` (depth 1-5,
  optionally the validation first) and `ModelCheckReport` (findings by section, advice, text and JSON); every
  `Finding` has a `section` (`Section.CONSTRUCTION`, `ADDITIONAL`, `RUNTIME_CHANCE`), findings are listed once,
  `findings.csv` starts with the section; `SiSiSettings.model_check()`; CLI `--check [--depth N] [--validate]
  [--json]`. Logging to `alps_api.sisi`.
- `PassDocument.revision` and `current_validation`; `validate()` reuses its last report while the document is
  unchanged and the checks are the same.
- Fix: the line of an invalid literal in JSON-LD whose IRIs were repaired is now its line in the file, as in
  alps.java.api (it was line 1). Found by the conformance suite.
- Durations as in alps.java.api: duration literals with more than 2,147,483,647 years, months, days, hours or minutes
  are reported as invalid (Jena's limit); white space around them means only spaces, tabs and line breaks. A timeout
  gives no `timeout_duration` where Java's `Duration.parse` leaves the range of a long of seconds, nor where a
  `timedelta` cannot hold it (beyond 999,999,999 days); such timeouts raised an `OverflowError` before.
- Fix: the line of an invalid literal (`LITERAL_INVALID`) is now the one alps.java.api names: in Turtle where the
  literal starts (a light token scan, escapes resolved), in RDF/XML where its element is closed (the XML parser's
  position); N-Triples and JSON-LD still search the text. The search found the value too early when it also stood
  in a comment, a longer string, an IRI or an attribute, and not at all when written with escapes or entities.
- Editing is fast for large models, as in alps.java.api 1.1.1: an added statement adds only what it entails, a
  removed one takes out only those of its conclusions that no remaining statement entails, instead of recomputing
  all inferences at almost every step. Building a model of 200 states took 104 s and deleting 200 states 42 s;
  1,000 states now take about 0.5 s to build and 0.7 s to delete. Results are unchanged.
- Validation findings that tie in severity, rule and element are ordered by their message, so the order is the same
  in all PASS libraries; strings compare by UTF-16 code units, as in Java.
- Fix: validation splits the IRIs of types and properties into namespace and local name as Jena does (the local
  name is the longest XML name at the end that starts with a letter or `_`). A type such as
  `standard-pass-ont#1Subject` or `standard-pass-ont#Fully%20Specified` is not in the PASS namespace, as in Java;
  1.1.0 reported it as an unknown class. Found by the conformance suite.
- Fix: the structure check (SHACL) keeps findings for every node that appears in the document's own statements,
  also as a predicate only, as in Java.
- The checks against alps.java.api now use the shared conformance suite
  ([alps.conformance](https://github.com/I2PM/alps.conformance)) instead of files of their own; GitHub Actions run
  the tests against it on Python 3.10 to 3.14. SiSi follows alps-sisi 1.1.1 (which is now versioned with
  alps.java.api).
- Package metadata: links to the issue tracker and the conformance suite.

## 1.1.0 (2026-12-09)

The first release: the Python counterpart of alps.java.api 1.1.0, built on rdflib. Its version follows Standard
PASS 1.1.0 and the Java library.

- Load and save RDF/XML, JSON-LD, Turtle and N-Triples; RDF/XML and JSON-LD are told apart by content.
- Typed views of process models, layers, subjects, behaviors, states, transitions, conditions, message
  specifications and message exchanges, with kinds (enums) for their variants.
- Reading through inference over the bundled Standard PASS 1.1.0 and ALPS 0.9.0 ontologies (class and property
  hierarchies, inverse properties), so links read from both ends.
- Editing that keeps the model consistent, and cascading delete; generic values, links and types by IRI.
- Saving writes links in both directions by default (`Links.AS_STATED` for exact output).
- Tolerant loading: invalid IRIs are repaired and reported (or refused in strict mode); values that do not match
  their datatype are kept and reported. rdflib's own normalization of values is switched off while loading.
- Validation (`doc.validate()`): structure (SHACL, with pySHACL), contradictions, link types, behaviors and
  interaction; switchable, and optionally run on load or save.
- Snapshots (`model.snapshot()`): immutable plain-Python copies for fast runtime use.
- `StandardPass` and `Alps`: the IRIs of all ontology terms.
- SiSi (`alps_api.sisi`, experimental): the model check and simulation of the ALPS Visio add-in, ported from the
  Java port alps-sisi 0.1.0, with CSV and HTML reports and the `alps-sisi` command.

Reading, validation, snapshots and SiSi give the Java library's results on all test and real models, and editing
writes the same statements (see "Same results as alps.java.api" in the README).
