"""The version of the tree tools' rules (who may stop or reattach whom, and when).

`sampan tree enable` writes this number into the enable stamp and the tools work only while the stamp's number is this one,
so an upgrade does not ask a person to enable again, and a version that changed the rules does. The tests in
tests/test_tree_rules.py make a change of the rules fail until this number is raised by one (and the baseline there is
updated). Raise it when the rules change: who may be stopped, who may reattach, when it is refused, what a refusal
depends on. Not for wording, logging or speed. This file is left out of the guarded text on purpose: it is the number.
"""
TREE_RULES = 1
