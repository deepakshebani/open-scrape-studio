"""Project Run: read the sources of a project, keep the jobs it wants and give every job a verdict.

Which sources and which jobs is said once, in the project (tab Projects), not here. What the verdicts mean is in
studio/verify.py; how a source is read is in engine/collect.py.
"""
META = {
    "name": "project-run",
    "rows": "counts",
    "inside": True,
    "repeats": True,
    "title": "Project Run",
    "description": "Read a project's sources, keep the jobs it wants and give every one a verdict: true, false or scrape again.",
    "common": False,
    "judged": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "which": {"type": "string", "enum": ["all", "due", "failed"], "default": "all", "title": "Sources: all, the ones that are due, or the ones that failed"},
            "sources": {"type": "array", "items": {"type": "string"}, "default": [], "maxItems": 5000, "title": "Only these sources (keys from the Checks tab)"},
            "checks": {"type": "boolean", "default": True, "title": "Then look again at the jobs whose date has come"},
            "once": {"type": "array", "items": {"type": "string", "maxLength": 300}, "default": [], "maxItems": 20, "title": "Only these searches, which the project does not keep: words | place"},
        },
    },
}


def run(ctx):
    from engine.collect import Collector
    from studio import projects
    i = ctx.input
    Collector(ctx, projects.get(ctx.project)).run(i["which"], i["sources"], i["checks"], i["once"])
