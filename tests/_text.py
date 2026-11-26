"""File access for the structural tests: the repo's own artefacts."""
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


ORACLE_DIR = os.path.join(REPO, "requirements")


def read_rel(path):
    with open(os.path.join(REPO, path), "r", encoding="utf-8") as f:
        return f.read()


def wf(name):
    return read_rel(".github/workflows/%s.yml" % name)


def readme():
    return read_rel("README.md")


def doc(name):
    for f in os.listdir(os.path.join(REPO, "docs")):
        if f.startswith(name):
            return read_rel("docs/" + f)
    raise AssertionError("no arc42 chapter %s under docs/" % name)


def prompt(name):
    return read_rel(".github/prompts/%s.md" % name)


def script(name):
    return read_rel(".github/scripts/%s" % name)
