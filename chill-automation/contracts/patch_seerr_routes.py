"""Fail-closed build-time patch for Seerr's null scheduler regression.

The patch is deliberately exact-match: an upstream layout change needs review,
not silently starting an unpatched daemon. Runtime regressions are tested against
the resulting route handlers during the package build.
"""
from pathlib import Path
import sys

path = Path(sys.argv[1])
source = path.read_text()
replacements = [
    ('job.job.nextInvocation()', 'job.job?.nextInvocation() ?? null', 1),
    ('scheduledJob.job.nextInvocation()', 'scheduledJob.job?.nextInvocation() ?? null', 3),
    (
        '    scheduledJob.job.invoke();',
        "    if (!scheduledJob.job) {\n"
        "        return next({ status: 409, message: 'Job schedule is invalid; repair settings and restart Seerr.' });\n"
        "    }\n"
        '    scheduledJob.job.invoke();',
        1,
    ),
    (
        '    const result = (0, node_schedule_1.rescheduleJob)(scheduledJob.job, req.body.schedule);',
        "    if (!scheduledJob.job) {\n"
        "        return next({ status: 409, message: 'Job schedule is invalid; repair settings and restart Seerr.' });\n"
        "    }\n"
        '    const result = (0, node_schedule_1.rescheduleJob)(scheduledJob.job, req.body.schedule);',
        1,
    ),
]
for before, after, count in replacements:
    if source.count(before) != count:
        raise SystemExit('Seerr source changed: null-job patch requires review')
    source = source.replace(before, after)
path.write_text(source)
