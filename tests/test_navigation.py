from Lushan.ui.navigation import PageLayer


class Widget:
    def __init__(self, parent=None, **kwargs):
        self.parent, self.visible, self.options, self.alive = parent, [], {}, True
    def pack_slaves(self): return list(self.visible)
    def pack_info(self): return dict(self.options)
    def pack(self, **options):
        self.options = options
        self.parent.visible.append(self)
    def pack_forget(self): self.parent.visible.remove(self)
    def destroy(self):
        self.alive = False
        if self in self.parent.visible:
            self.pack_forget()
    def winfo_exists(self): return self.alive


def test_nested_back_restores_only_visible_source_in_original_order(monkeypatch):
    monkeypatch.setattr('Lushan.ui.navigation.ctk.CTkFrame', Widget)
    monkeypatch.setattr('Lushan.ui.navigation.dismiss_action_menu', lambda _: None)
    parent = Widget()
    first, second, hidden = (Widget(parent) for _ in range(3))
    first.pack(side='top', fill='x', padx=12)
    second.pack(fill='both', expand=True)
    outer = PageLayer(parent)
    assert parent.pack_slaves() == [outer.frame]
    assert first.alive and second.alive
    inner = PageLayer(parent)
    inner.close()
    assert parent.pack_slaves() == [outer.frame]
    outer.close()
    assert parent.pack_slaves() == [first, second]
    assert first.pack_info() == {'side': 'top', 'fill': 'x', 'padx': 12}
    assert hidden.alive and hidden not in parent.pack_slaves()
    outer.close()
    assert parent.pack_slaves() == [first, second]


def test_destroyed_source_is_not_restored(monkeypatch):
    monkeypatch.setattr('Lushan.ui.navigation.ctk.CTkFrame', Widget)
    monkeypatch.setattr('Lushan.ui.navigation.dismiss_action_menu', lambda _: None)
    parent = Widget()
    source = Widget(parent)
    source.pack(fill='both')
    layer = PageLayer(parent)
    source.destroy()
    layer.close()
    assert parent.pack_slaves() == []
