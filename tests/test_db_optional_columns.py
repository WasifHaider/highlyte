from backend import db


class _Table:
    def __init__(self, log, fail_on):
        self.log, self.fail_on, self.fields = log, fail_on, None

    def update(self, fields):
        self.fields = fields
        return self

    def eq(self, *_):
        return self

    def execute(self):
        if any(c in self.fields for c in self.fail_on):
            raise RuntimeError("Could not find the 'revisions' column of 'clips' in the schema cache")
        self.log.append(self.fields)


class _Client:
    def __init__(self, fail_on=("revisions",)):
        self.log, self.fail_on = [], fail_on

    def table(self, name):
        return _Table(self.log, self.fail_on)


def test_clip_updates_retry_without_a_column_the_database_lacks(monkeypatch):
    c = _Client()
    monkeypatch.setattr(db, "get_client", lambda: c)
    db.update_clip_checked("j-0", {"spec": {}, "revisions": []})
    db.update_clip("j-0", {"style": {}, "revisions": [1]})
    assert c.log == [{"spec": {}}, {"style": {}}]


def test_other_clip_update_errors_still_raise(monkeypatch):
    c = _Client(fail_on=("spec",))
    monkeypatch.setattr(db, "get_client", lambda: c)
    try:
        db.update_clip_checked("j-0", {"spec": {}})
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected the error")
