# This module makes `config` a package and imports the Celery app so that
# @shared_task decorators and autodiscovery work from manage.py.
from .celery import app as celery_app

__all__ = ("celery_app",)
