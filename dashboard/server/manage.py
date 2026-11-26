#!/usr/bin/env python
"""Django management entry point for the JobPilot dashboard (dev use; `jobpilot dashboard`
is the normal way to run it)."""

import os
import sys

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "jobpilot_dashboard.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)
