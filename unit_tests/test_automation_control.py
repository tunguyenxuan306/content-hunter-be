from types import SimpleNamespace

from app.services.automation_control import publishing_is_stopped


class FakeQuery:
    def __init__(self, row):
        self.row = row

    def filter(self, *_conditions):
        return self

    def first(self):
        return self.row


class FakeDB:
    def __init__(self, row):
        self.row = row

    def query(self, _model):
        return FakeQuery(self.row)


def test_automation_control_fails_closed_when_singleton_row_is_missing():
    assert publishing_is_stopped(FakeDB(None)) is True


def test_automation_control_respects_emergency_stop_state():
    assert publishing_is_stopped(FakeDB(SimpleNamespace(emergency_stop=True))) is True
    assert publishing_is_stopped(FakeDB(SimpleNamespace(emergency_stop=False))) is False
