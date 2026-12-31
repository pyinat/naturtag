from PySide6.QtCore import QObject
from shiboken6 import delete

from naturtag.utils.tasks import RequestTracker, task_group


def test_request_tracker():
    requests = RequestTracker()
    first = requests.new()
    assert requests.is_current(first)

    second = requests.new()
    assert not requests.is_current(first)
    assert requests.is_current(second)


def test_request_tracker__deleted_owner():
    owner = QObject()
    requests = RequestTracker(owner)
    request_id = requests.new()
    assert requests.is_current(request_id)

    delete(owner)
    assert not requests.is_current(request_id)


def test_task_group():
    obj_1, obj_2 = object(), object()
    assert task_group(obj_1, 'images') == task_group(obj_1, 'images')
    assert task_group(obj_1, 'images') != task_group(obj_2, 'images')
    assert task_group(obj_1, 'images').startswith('images-')
