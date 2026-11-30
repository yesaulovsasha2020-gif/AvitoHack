# Validator template inference dependencies
Minimal unmodified source subset used by the constraint compiler.
- online-judge-tools/template-generator, commit df01cb4, MIT (see template-generator.LICENSE).
- PLY 3.11, BSD license notices in lex.py and yacc.py.

Only minimum input format tree inference and its imports are included. No
networking, code generation or command-line entrypoints are used.
