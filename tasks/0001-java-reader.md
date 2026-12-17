# Teach Coda to read Java

An example task, written to show the format. It is real work, but nobody has
decided Java is a priority; ask first before treating it as scheduled.

## Goal

Coda can tell whether a Java class, interface, enum or method named in a plan
exists, and whether anything outside its own file uses it.

## Context

Read `AGENTS.md`, the Languages section of `README.md` (including **Adding a
language**, which lists every file a new language touches), and
`coda/languages/go.py` (the closest model: a tokenizer, not a compiler).
A language is one module under `coda/languages/` that sets `NAME` and
`EXTENSIONS` and defines `declarations`, `uses` and `is_public_api`. It is
switched on in `_NAMES` in `coda/languages/__init__.py`, its extensions and
build file are registered in `coda/langs.py`, its tool is listed in
`coda/cli.py`, and two existing tests hard-code the number of languages.
Checker code must not change. Standard library only. A tokenizer that skips
comments and strings is enough; do no type resolution.

## Done looks like

- Add `coda/languages/java.py` with `NAME = 'java'` and `EXTENSIONS = ('.java',)`
- Add `declarations` to `coda/languages/java.py` finding classes, interfaces, enums, records and methods, with each method qualified by its class (Class.method)
- Add `uses` to `coda/languages/java.py` returning where each identifier appears outside comments and strings
- Add `is_public_api` to `coda/languages/java.py` so a `public` top-level type is not demanded to have an internal caller
- Register `java` in `_NAMES` in `coda/languages/__init__.py`
- Add the Java extension to `SOURCE_EXTENSIONS` in `coda/langs.py`
- Add the Java build files (pom.xml and build.gradle) to `_MARKERS` in `coda/langs.py`
- Add the Java build tools (mvn and gradle) to `_LANGUAGE_TOOLS` in `coda/cli.py`
- Update the two tests in `tests/test_languages.py` that count languages, so they expect five
- Add `test_java_build_files_are_detected` in `tests/test_languages.py` showing a repository with each Java build file is detected as Java
- Add `test_java_declarations` in `tests/test_languages.py`
- Add `test_java_ignores_names_in_comments_and_strings` in `tests/test_languages.py`
- Update the Languages table in `README.md` to include Java

## Do not

- Change anything under `coda/checkers/`.
- Add a third-party dependency.
- Edit `AUDIT.md` by hand.
- Detect test frameworks (JUnit `@Test`, `@Disabled`). Treating Java methods as
  tests or skipped tests would make Coda block more often, which needs its own
  task and its own reason.

## Needs a person

Which build files mean "this is a Java project" for `coda doctor`. Pick
pom.xml and build.gradle, as the lines above say, and mention it in your final
message. Detection lives in `_MARKERS` in `coda/langs.py`; the tools shown in
`coda doctor` live in `_LANGUAGE_TOOLS` in `coda/cli.py`.
