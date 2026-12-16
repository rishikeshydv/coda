# Teach Coda to read Java

An example task, written to show the format. It is real work, but nobody has
decided Java is a priority; ask first before treating it as scheduled.

## Goal

Coda can tell whether a Java class, interface, enum or method named in a plan
exists, and whether anything outside its own file uses it.

## Context

Read `AGENTS.md`, the Languages section of `README.md`, and
`coda/languages/go.py` (the closest model: a tokenizer, not a compiler).
A language is one module under `coda/languages/` that sets `NAME` and
`EXTENSIONS` and defines `declarations`, `uses` and `is_public_api`; it is
switched on by adding its name to `_NAMES` in `coda/languages/__init__.py`.
Checker code must not change. Standard library only. A tokenizer that skips
comments and strings is enough; do no type resolution.

## Done looks like

- Add `coda/languages/java.py` with `NAME = 'java'` and `EXTENSIONS = ('.java',)`
- Add `declarations` to `coda/languages/java.py` finding classes, interfaces, enums, records and methods, with each method qualified by its class (Class.method)
- Add `uses` to `coda/languages/java.py` returning where each identifier appears outside comments and strings
- Add `is_public_api` to `coda/languages/java.py` so a `public` top-level type is not demanded to have an internal caller
- Register `java` in `_NAMES` in `coda/languages/__init__.py`
- Add `test_java_declarations` in `tests/test_languages.py`
- Add `test_java_ignores_names_in_comments_and_strings` in `tests/test_languages.py`
- Update the Languages table in `README.md` to include Java
- Run `python3 -m pytest -q` and confirm it passes
- Run `python3 scripts/verify.py` and confirm it passes

## Do not

- Change anything under `coda/checkers/`.
- Add a third-party dependency.
- Edit `AUDIT.md` by hand.

## Needs a person

Which build files mean "this is a Java project" (`pom.xml`, `build.gradle`)
for `coda doctor`. Pick `pom.xml` and `build.gradle` and say so in your final
message if you add detection.
