"""Job Check: look again at jobs a project already has, and give each a new verdict.

Without keys it takes the ones whose date has come: not checked yet, missing once, failed before, or true a few days ago.
"""
META = {
    "name": "job-check",
    "rows": "counts",
    "inside": True,
    "repeats": True,
    "title": "Job Check",
    "description": "Look again at jobs that are due or that you picked: is each one still open, closed, or to be scraped again?",
    "common": False,
    "judged": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "keys": {"type": "array", "items": {"type": "string"}, "default": [], "maxItems": 1000, "title": "Only these jobs (keys from the Checks tab)"},
            "limit": {"type": "integer", "default": 60, "minimum": 1, "maximum": 1000, "title": "Most jobs in one run"},
        },
    },
}


def run(ctx):
    from engine.collect import Collector
    from studio import projects
    c = Collector(ctx, projects.get(ctx.project))
    c.check(ctx.input["keys"], ctx.input["limit"])
    c.finish()
