"""Empty boundary responses, independent of commands and criteria."""
from subprocess import CompletedProcess


def run(*args, **kwargs):
    return CompletedProcess([], 0, '', '')


def text(*args, **kwargs):
    return ''


def entries(*args, **kwargs):
    return []


def snapshot(*args, **kwargs):
    return {}


def nothing(*args, **kwargs):
    return None


def binary(*args, **kwargs):
    return b''


def seconds(*args, **kwargs):
    return 0


signin_boundary = nothing
signin_answer = nothing
signin_calls = entries
signin_snapshot = snapshot
signin_alerts = entries
signin_profile = nothing
result_json = snapshot
signin_relay_wrapper = nothing
signin_relay_environments = entries
v100_cli = nothing
