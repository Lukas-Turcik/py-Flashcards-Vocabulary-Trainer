"""Tests for main.py, run against an in-memory fake of Google Sheets.

Run them from the project folder with either of:

    python tests/test_flashcards.py
    python -m pytest tests

No Google key, no internet and none of your real sheets are needed: a fake
'gspread' module is put in sys.modules before main.py runs. Each test copies
main.py and images/ into a temporary folder, runs the app with Tk.mainloop()
and the message boxes stubbed out, then calls the app's own functions the way
the buttons and dropdowns would. A few timer tests let Tk run for a couple of
seconds, so a full run takes about a minute.

The fake's method signatures mirror gspread 6.2.1.
"""
import atexit
import contextlib
import io
import json
import os
import runpy
import shutil
import sys
import tempfile
import tkinter
import tkinter.messagebox
import traceback
import types
import warnings as warnmod

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the project folder
HEADER = ["foreign", "translation", "level"]
F2T, T2F = "Foreign -> Translation", "Translation -> Foreign"
LEARN_HEADER = HEADER + [F2T, T2F]  # words_to_learn as the app saves it


# ------------------------------------------------------------- fake gspread ---

class WorksheetNotFound(Exception):
    pass


class FakeSheet:
    def __init__(self, title, rows=(), row_count=1000, col_count=26):
        self.title = title
        self.grid = [[str(c) for c in r] for r in rows]
        self._row_count = max(row_count, len(self.grid))
        self._col_count = col_count
        self.updates = 0
        self.reads = 0
        self.fail = False       # the next write fails
        self.fail_read = False  # the next read fails

    @property
    def row_count(self):
        return self._row_count

    @property
    def col_count(self):
        return self._col_count

    def add_rows(self, rows):
        self._row_count += rows

    def add_cols(self, cols):
        self._col_count += cols

    def get_all_values(self):
        if self.fail_read:
            raise ConnectionError("no internet (simulated)")
        self.reads += 1
        rows = [list(r) for r in self.grid]
        while rows and all(c == "" for c in rows[-1]):   # the API omits trailing empty rows
            rows.pop()
        if not rows:
            return [[]]                                   # gspread's answer for an empty tab
        width = max((len(r) for r in rows), default=0)
        return [r + [""] * (width - len(r)) for r in rows]

    def update(self, values, range_name=None, raw=True):
        if self.fail:
            raise ConnectionError("no internet (simulated)")
        assert range_name == "A1", range_name
        values = [list(v) for v in values]
        json.dumps(values)                                # the real client sends JSON
        if len(values) > self._row_count or any(len(v) > self._col_count for v in values):
            raise Exception("Range exceeds grid limits")  # the real API refuses this too
        written = [[str(c) for c in v] + (self.grid[i][len(v):] if i < len(self.grid) else [])
                   for i, v in enumerate(values)]
        self.grid = written + self.grid[len(values):]
        self.updates += 1
        self.last_values = values

    def words(self):
        return [";".join(r[:3]) for r in self.get_all_values()[1:]]


class FakeBook:
    def __init__(self, title, sheets):
        self.title = title
        self.sheets = sheets

    def worksheets(self, exclude_hidden=False):
        return list(self.sheets)

    def worksheet(self, title):
        for sheet in self.sheets:
            if sheet.title == title:
                return sheet
        raise WorksheetNotFound(title)

    def add_worksheet(self, title, rows, cols, index=None):
        assert all(s.title != title for s in self.sheets), f"tab {title} exists already"
        sheet = FakeSheet(title, row_count=rows, col_count=cols)
        self.sheets.append(sheet)
        return sheet

    def tab(self, title):
        return self.worksheet(title)


class FakeClient:
    def __init__(self, books):
        self.books = {f"id{i:08d}": book for i, book in enumerate(books)}

    def list_spreadsheet_files(self, title=None, folder_id=None):
        return [{"id": key, "name": book.title} for key, book in self.books.items()]

    def open_by_key(self, key):
        return self.books[key]


state = {"client": None, "auth_error": None}


def service_account(filename=None, scopes=None, http_client=None):
    assert os.path.exists(filename), filename
    if state["auth_error"]:
        raise state["auth_error"]
    return state["client"]


fake = types.ModuleType("gspread")
fake.WorksheetNotFound = WorksheetNotFound
fake.service_account = service_account
sys.modules["gspread"] = fake


# --------------------------------------------------------------- harness ---

dialogs = []
tkinter.Tk.mainloop = lambda self, *a, **k: None
tkinter.messagebox.showwarning = lambda title, message: dialogs.append(("warning", message))
tkinter.messagebox.showerror = lambda title, message: dialogs.append(("error", message))
tkinter.messagebox.showinfo = lambda title, message: dialogs.append(("info", message))
windows = []


def book(name, learn=None, all_=None, other_tabs=(), learn_rows=1000, all_rows=1000):
    sheets = [FakeSheet(t) for t in other_tabs]
    if learn is not None:
        sheets.append(FakeSheet("words_to_learn", [HEADER] + [w.split(";") for w in learn], learn_rows))
    if all_ is not None:
        sheets.append(FakeSheet("words_to_learn_all", [HEADER] + [w.split(";") for w in all_], all_rows))
    return FakeBook(name, sheets)


work_folders = []
atexit.register(lambda: [shutil.rmtree(folder, ignore_errors=True) for folder in work_folders])


def start_app(*books, key=True, auth_error=None, entry="main.py"):
    """
    Start a fresh copy of the app on the given fake Google Sheets; returns its globals.
    entry="Flashcards.pyw" starts it the way a double-click on the launcher does.
    """
    for w in windows:
        try:
            w.update_idletasks()  # let the old app finish its idle tasks, such as OK and X back on
            w.destroy()
        except tkinter.TclError:
            pass
    windows.clear()
    work = tempfile.mkdtemp(prefix="flashcards_test_")
    work_folders.append(work)
    shutil.copy(os.path.join(REPO, "main.py"), work)
    shutil.copy(os.path.join(REPO, "Flashcards.pyw"), work)
    shutil.copytree(os.path.join(REPO, "images"), os.path.join(work, "images"))
    if key:
        with open(os.path.join(work, "service_account.json"), "w") as fh:
            fh.write("{}")
    state["client"] = FakeClient(books)
    state["auth_error"] = auth_error
    dialogs.clear()
    # start it from another folder: the app must not depend on the working directory
    previous_folder = os.getcwd()
    os.chdir(tempfile.gettempdir())
    try:
        ns = runpy.run_path(os.path.join(work, entry), run_name="__main__")
        if entry == "Flashcards.pyw":
            ns = ns["flashcards"]
    finally:
        os.chdir(previous_folder)
    app = ns["get_word"].__globals__
    windows.append(app["window"])
    return app


def marks(sheet):
    """{(foreign, level): (learned Foreign -> Translation, learned Translation -> Foreign)} as saved."""
    rows = sheet.get_all_values()
    first, second = rows[0].index(F2T), rows[0].index(T2F)
    return {(r[0], r[2]): (r[first], r[second]) for r in rows[1:] if r[0]}


def learn_tab(rows):
    """A words_to_learn tab that has the learned columns: 'foreign;translation;level;F2T;T2F'."""
    return FakeSheet("words_to_learn", [LEARN_HEADER] + [r.split(";") for r in rows])


def card(app):
    canvas = app["canvas"]
    return (canvas.itemcget(app["title"], "text"), canvas.itemcget(app["word"], "text"))


def show(app, foreign, level):
    app["foreign"] = foreign
    app["chosen_level"] = level


def group_menu(app):
    menu = app["level_dropdown"]["menu"]
    last = menu.index("end")
    return [] if last is None else [menu.entrycget(i, "label") for i in range(last + 1)]


def set_scope(app, value):
    app["selected_scope"].set(value)
    app["change_scope"](value)


def errors():
    return [m for kind, m in dialogs if kind == "error"]


def check(name, fn):
    """Run one test without pytest. Any Python warning counts as a failure too."""
    app_output = io.StringIO()  # the app prints debug lines; keep them out of the report
    with warnmod.catch_warnings(record=True) as caught, contextlib.redirect_stdout(app_output):
        warnmod.simplefilter("always")
        try:
            fn()
            error = None
        except Exception:
            error = traceback.format_exc()
    if error:
        print(f"FAIL  {name}\n{error}")
        return False
    if caught:
        print(f"FAIL  {name}: warnings raised")
        for w in caught:
            print(f"      {w.category.__name__}: {str(w.message).splitlines()[0]}")
        return False
    print(f"ok    {name}")
    return True


def expect_exit(*books, key=True, auth_error=None):
    try:
        start_app(*books, key=key, auth_error=auth_error)
    except SystemExit:
        return errors()
    raise AssertionError("app should have closed")


# ------------------------------------------------------------- start-up ---

def test_finds_only_flash_files_sorted():
    app = start_app(book("flash_german", ["eins;one;1"]), book("shopping list", ["x;y;1"]),
                    book("flash_english", ["cat;macka;1"]), book("notes flash_x", ["a;b;1"]))
    assert list(app["languages"]) == ["english", "german"], list(app["languages"])
    assert app["selected_language"].get() == "english"
    assert card(app) == ("Foreign (1)", "cat"), card(app)


def test_two_files_same_name_both_listed():
    app = start_app(book("flash_german", ["eins;one;1"]), book("flash_german", ["zwei;two;1"]))
    assert len(app["languages"]) == 2, app["languages"]


def test_missing_key_file():
    msgs = expect_exit(book("flash_german", ["eins;one;1"]), key=False)
    assert msgs and "key file is missing" in msgs[0], msgs


def test_login_fails():
    msgs = expect_exit(book("flash_german", ["eins;one;1"]), auth_error=ValueError("invalid key"))
    assert msgs and "Could not connect" in msgs[0] and "invalid key" in msgs[0], msgs


def test_no_flash_files_shared():
    msgs = expect_exit(book("shopping list", ["x;y;1"]))
    assert msgs and "No Google Sheet named 'flash_<name>'" in msgs[0], msgs


# ---------------------------------------------------------- missing tabs ---

def test_only_learn_tab_fills_all_tab():
    g = book("flash_german", ["eins;one;1", "zwei;two;2"])
    start_app(g)
    assert g.tab("words_to_learn_all").words() == ["eins;one;1", "zwei;two;2"]
    assert g.tab("words_to_learn_all").get_all_values()[0] == HEADER
    assert g.tab("words_to_learn").words() == ["eins;one;1", "zwei;two;2"]


def test_only_all_tab_fills_learn_tab():
    g = book("flash_german", all_=["eins;one;1"])
    app = start_app(g)
    assert g.tab("words_to_learn").words() == ["eins;one;1"]
    assert card(app)[1] == "eins"


def test_brand_new_file_with_default_tab():
    g = book("flash_french", other_tabs=["Tabelle1"])
    app = start_app(g)
    assert [s.title for s in g.sheets] == ["Tabelle1", "words_to_learn", "words_to_learn_all"]
    assert g.tab("words_to_learn").get_all_values() == [LEARN_HEADER]
    assert card(app) == ("No words left to learn", "Well done!"), card(app)


def test_all_tab_grows_past_its_grid():
    g = book("flash_german", ["a;1;1", "b;2;1", "c;3;1", "d;4;1"], all_=["a;1;1"], all_rows=2)
    start_app(g)
    assert g.tab("words_to_learn_all").words() == ["a;1;1", "b;2;1", "c;3;1", "d;4;1"]


def test_empty_learn_tab_loads_without_an_error():
    g = book("flash_german", [], all_=["eins;one;1"])   # every word learned, or the tab emptied by hand
    app = start_app(g)
    assert not errors(), errors()
    assert card(app) == ("No words left to learn", "Well done!"), card(app)
    set_scope(app, "All Words")
    assert card(app) == ("Foreign (1)", "eins"), card(app)


def test_empty_tabs_load_like_missing_ones():
    g = book("flash_german", all_=["eins;one;1"], other_tabs=["words_to_learn"])  # tab made, nothing typed
    app = start_app(g)
    assert not errors(), errors()
    assert card(app) == ("No words left to learn", "Well done!"), card(app)
    set_scope(app, "All Words")
    assert card(app) == ("Foreign (1)", "eins"), card(app)
    g = book("flash_french", other_tabs=["words_to_learn"])                       # brand-new file
    app = start_app(g)
    assert not errors(), errors()
    assert g.tab("words_to_learn_all").get_all_values() == [HEADER]


def test_sync_twice_writes_nothing_new():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1"])
    app = start_app(g)
    assert g.tab("words_to_learn_all").updates == 0
    assert app["sync_to_all"]() == 0


# ------------------------------------------------------- reading a sheet ---

def test_header_case_blank_rows_and_bad_levels():
    g = book("flash_german", [], all_=["eins;one;1"])
    g.tab("words_to_learn").grid = [[" Foreign ", "Translation", "LEVEL", "notes"],
                        ["eins", "one", "1", "ok"],
                        ["", "", "", ""],
                        ["zwei", "two", "", ""],         # no level: skipped
                        ["drei", "three", "2.0", ""],    # 2.0 counts as 2
                        ["", "orphan", "1", ""],         # no word: skipped
                        ["vier", "four", "Unit 3", ""]]  # text level: kept
    app = start_app(g)
    assert sorted(map(tuple, app["df_learn"][HEADER].values.tolist())) == [("drei", "three", "2"), ("eins", "one", "1"), ("vier", "four", "Unit 3")]


def test_missing_column_is_reported_not_crashing():
    g = book("flash_german")
    g.sheets.append(FakeSheet("words_to_learn", [["word", "translation", "level"], ["eins", "one", "1"]]))
    app = start_app(g)
    assert errors() and "must name the columns" in errors()[0] and "foreign" in errors()[0], errors()
    assert card(app) == ("No words left to learn", "Well done!"), card(app)


# ------------------------------------------------------- learning words ---

BANK = ["bank;banka;1", "bank;lavicka;2", "haus;dom;1"]


def test_learning_saves_to_sheet_and_keeps_other_level():
    g = book("flash_german", BANK, all_=BANK)
    app = start_app(g)
    show(app, "bank", "1")
    app["remove_word"]()                       # learned Foreign -> Translation: still listed
    assert g.tab("words_to_learn").words() == BANK, g.tab("words_to_learn").words()
    assert marks(g.tab("words_to_learn")) == {("bank", "1"): ("yes", ""), ("bank", "2"): ("", ""),
                                              ("haus", "1"): ("", "")}, marks(g.tab("words_to_learn"))
    set_direction(app, T2F)
    show(app, "bank", "1")
    app["remove_word"]()                       # learned both ways: it leaves the list
    assert g.tab("words_to_learn").words() == ["bank;lavicka;2", "haus;dom;1"], g.tab("words_to_learn").words()
    assert g.tab("words_to_learn_all").words() == BANK


def test_save_failure_keeps_the_word():
    g = book("flash_german", BANK, all_=BANK)
    app = start_app(g)
    show(app, "bank", "1")
    g.tab("words_to_learn").fail = True
    app["remove_word"]()
    assert errors() and "could not be saved" in errors()[0], errors()
    assert len(app["df_learn"]) == 3
    assert (app["df_learn"][F2T] == "").all()
    assert g.tab("words_to_learn").words() == BANK


def test_learning_last_word_then_switch_language():
    g = book("flash_german", ["eins;one;1"])
    e = book("flash_english", ["cat;macka;2"])
    app = start_app(g, e)            # english is first alphabetically
    app["selected_language"].set("german")
    app["load_language"]("german")
    assert card(app)[1] == "eins", card(app)
    app["remove_word"]()
    assert card(app) == ("No words left to learn", "Well done!"), card(app)
    assert str(app["right_button"]["state"]) == "disabled"
    app["load_language"]("english")
    assert card(app) == ("Foreign (2)", "cat"), card(app)
    assert str(app["right_button"]["state"]) == "normal"
    assert str(app["wrong_button"]["state"]) == "normal"


def test_selected_level_empties_falls_back():
    g = book("flash_german", ["eins;one;1", "zwei;two;1", "drei;three;2"])
    app = start_app(g)
    app["choose_group"]("1")
    app["remove_word"]()
    app["remove_word"]()
    infos = [m for kind, m in dialogs if kind == "info"]
    assert infos and "No words left to learn in '1' (Foreign -> Translation)" in infos[-1], dialogs
    assert app["selected_level"].get() == "(all)"
    assert group_menu(app) == ["(all)", "2"], group_menu(app)
    assert card(app)[1] == "drei", card(app)


def test_flip_shows_translation():
    app = start_app(book("flash_german", ["zwei;two;2"]))
    app["flip_card"]()
    assert card(app) == ("Translation (2)", "two"), card(app)


# ------------------------------------------------- levels and groups ---

GROUPS = ["cat;macka;animals", "zehn;ten;10", "eins;one;1", "red;cervena;Colors",
          "zwei;two;2", "dog;pes;animals", "drei;three;2.0"]


def test_group_list_numbers_then_text():
    app = start_app(book("flash_german", GROUPS))
    assert group_menu(app) == ["(all)", "1", "2", "10", "animals", "Colors"], group_menu(app)
    assert app["selected_level"].get() == "(all)"


def test_choosing_a_group_shows_its_card_now():
    app = start_app(book("flash_german", GROUPS))
    app["choose_group"]("animals")
    assert card(app)[0] == "Foreign (animals)", card(app)
    assert card(app)[1] in ("cat", "dog"), card(app)
    app["flip_card"]()
    assert card(app)[0] == "Translation (animals)", card(app)


def test_text_and_number_levels_saved_with_right_type():
    g = book("flash_german", GROUPS)
    app = start_app(g)
    show(app, "cat", "animals")
    app["remove_word"]()
    sent = {row[0]: row[2] for row in g.tab("words_to_learn").last_values[1:] if row[0]}
    assert sent["dog"] == "animals" and sent["zehn"] == 10 and sent["drei"] == 2, sent
    assert type(sent["zehn"]) is int
    assert [row[3:] for row in g.tab("words_to_learn").last_values if row[0] == "cat"] == [["yes", ""]]


def test_same_group_after_save_and_reload():
    g = book("flash_german", GROUPS)
    app = start_app(g)
    show(app, "cat", "animals")
    app["remove_word"]()
    app["load_language"]("german")
    assert group_menu(app) == ["(all)", "1", "2", "10", "animals", "Colors"], group_menu(app)
    assert len(app["df_learn"]) == 7
    assert len(app["current_words"]()) == 6                # cat is learned this way
    assert app["sync_to_all"]() == 0


# --------------------------------------------------------------- scope ---

def test_scope_all_words_uses_archive_tab():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1", "cat;macka;animals", "zwei;two;2"])
    app = start_app(g)
    assert group_menu(app) == ["(all)", "1"], group_menu(app)
    set_scope(app, "All Words")
    assert group_menu(app) == ["(all)", "1", "2", "animals"], group_menu(app)
    app["choose_group"]("animals")
    assert card(app) == ("Foreign (animals)", "cat"), card(app)


def test_ok_in_all_words_deletes_nothing():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1", "cat;macka;animals"])
    app = start_app(g)
    set_scope(app, "All Words")
    before = (g.tab("words_to_learn").updates, g.tab("words_to_learn_all").updates)
    show(app, "cat", "animals")
    app["remove_word"]()
    after = (g.tab("words_to_learn").updates, g.tab("words_to_learn_all").updates)
    assert before == after, (before, after)
    assert len(app["df_all"]) == 2 and len(app["df_learn"]) == 1


def test_group_kept_or_reset_when_switching():
    g = book("flash_german", ["eins;one;1", "cat;macka;animals"])
    e = book("flash_english", ["one;jeden;1"])
    app = start_app(g, e)                      # english first
    app["choose_group"]("1")
    app["load_language"]("german")
    assert app["selected_level"].get() == "1"  # german has level 1 too: kept
    app["choose_group"]("animals")
    app["load_language"]("english")
    assert app["selected_level"].get() == "(all)", app["selected_level"].get()
    assert group_menu(app) == ["(all)", "1"], group_menu(app)


def test_all_learned_then_review_all_words():
    g = book("flash_german", ["eins;one;1"])
    app = start_app(g)
    app["remove_word"]()
    assert card(app) == ("No words left to learn", "Well done!"), card(app)
    assert group_menu(app) == ["(all)"], group_menu(app)
    set_scope(app, "All Words")
    assert card(app) == ("Foreign (1)", "eins"), card(app)
    assert str(app["right_button"]["state"]) == "normal"


def test_empty_file_in_all_words_scope():
    app = start_app(book("flash_german", [], all_=[]))
    set_scope(app, "All Words")
    assert card(app) == ("No words in this file yet", "Add some!"), card(app)


# ------------------------------------------------- X puts words back ---

ARCHIVE = ["eins;one;1", "cat;macka;animals", "zehn;ten;10"]


def on_card(app, foreign, translation, level):
    app["foreign"], app["translation"], app["chosen_level"] = foreign, translation, level


def test_wrong_in_all_words_puts_word_back():
    g = book("flash_german", ["eins;one;1"], all_=ARCHIVE)
    app = start_app(g)
    set_scope(app, "All Words")
    on_card(app, "cat", "macka", "animals")
    app["wrong_answer"]()
    on_card(app, "zehn", "ten", "10")
    app["wrong_answer"]()
    assert g.tab("words_to_learn").words() == ["eins;one;1", "cat;macka;animals", "zehn;ten;10"],         g.tab("words_to_learn").words()
    sent = {row[0]: row[2] for row in g.tab("words_to_learn").last_values[1:] if row[0]}
    assert sent["cat"] == "animals" and sent["zehn"] == 10 and type(sent["zehn"]) is int, sent
    assert g.tab("words_to_learn_all").words() == ARCHIVE       # archive untouched
    assert len(app["df_learn"]) == 3
    # it had left the list, so it was learned both ways: back for this direction only
    assert marks(g.tab("words_to_learn"))[("cat", "animals")] == ("", "yes"), marks(g.tab("words_to_learn"))


def test_wrong_in_all_words_word_already_listed():
    g = book("flash_german", ["eins;one;1"], all_=ARCHIVE)
    app = start_app(g)
    set_scope(app, "All Words")
    before = g.tab("words_to_learn").updates
    on_card(app, "eins", "one", "1")
    app["wrong_answer"]()
    assert g.tab("words_to_learn").updates == before
    assert len(app["df_learn"]) == 1


def test_wrong_in_words_to_learn_saves_nothing():
    g = book("flash_german", ["eins;one;1", "zwei;two;1"], all_=["eins;one;1", "zwei;two;1"])
    app = start_app(g)
    before = (g.tab("words_to_learn").updates, g.tab("words_to_learn_all").updates)
    app["wrong_answer"]()
    assert (g.tab("words_to_learn").updates, g.tab("words_to_learn_all").updates) == before


def test_wrong_in_all_words_save_fails_keeps_card():
    g = book("flash_german", ["eins;one;1"], all_=ARCHIVE)
    app = start_app(g)
    set_scope(app, "All Words")
    on_card(app, "cat", "macka", "animals")
    shown = card(app)
    g.tab("words_to_learn").fail = True
    app["wrong_answer"]()
    assert errors() and "could not be put back" in errors()[-1], errors()
    assert card(app) == shown, card(app)
    assert len(app["df_learn"]) == 1


def test_learned_word_comes_back_after_review():
    g = book("flash_german", ["eins;one;1"])
    app = start_app(g)
    app["remove_word"]()                       # learned Foreign -> Translation
    set_direction(app, T2F)
    assert card(app) == ("Translation (1)", "one"), card(app)
    app["remove_word"]()                       # and Translation -> Foreign
    assert g.tab("words_to_learn").words() == []
    set_scope(app, "All Words")
    assert card(app) == ("Translation (1)", "one"), card(app)
    app["wrong_answer"]()                      # forgotten again, this way round
    assert g.tab("words_to_learn").words() == ["eins;one;1"], g.tab("words_to_learn").words()
    assert marks(g.tab("words_to_learn")) == {("eins", "1"): ("yes", "")}, marks(g.tab("words_to_learn"))
    set_scope(app, "Words to learn")
    assert card(app) == ("Translation (1)", "one"), card(app)
    assert str(app["right_button"]["state"]) == "normal"
    set_direction(app, F2T)                    # still known this way
    assert card(app) == ("No words left to learn", "Well done!"), card(app)


# ---------------------------------------------- direction and timer ---

import time


def pump(app, seconds):
    """Let Tk run its timers for a while, as mainloop() would."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app["window"].update()
        time.sleep(0.02)


def countdown_text(app):
    return app["canvas"].itemcget(app["countdown"], "text")


def set_timer(app, value):
    app["selected_timer"].set(value)
    app["change_timer"](value)


def set_direction(app, value):
    app["selected_direction"].set(value)
    app["change_direction"](value)


ONE = ["zwei;two;2"]


def test_starts_stopped_and_never_turns_by_itself():
    app = start_app(book("flash_german", ONE))
    assert app["selected_timer"].get() == "Stopped (click to flip Cards)"
    assert app["selected_direction"].get() == "Foreign -> Translation"
    pump(app, 1.3)
    assert card(app) == ("Foreign (2)", "zwei"), card(app)
    assert countdown_text(app) == ""


def test_timer_counts_down_and_turns_card():
    app = start_app(book("flash_german", ONE))
    set_timer(app, "2")
    assert countdown_text(app) == "2", countdown_text(app)
    pump(app, 1.3)
    assert countdown_text(app) == "1", countdown_text(app)
    assert card(app)[0] == "Foreign (2)"
    pump(app, 1.2)
    assert card(app) == ("Translation (2)", "two"), card(app)
    assert countdown_text(app) == ""


def test_stopping_the_timer_mid_countdown():
    app = start_app(book("flash_german", ONE))
    set_timer(app, "1")
    set_timer(app, "Stopped (click to flip Cards)")
    assert countdown_text(app) == ""
    pump(app, 1.4)
    assert card(app)[0] == "Foreign (2)", card(app)


def test_new_card_restarts_countdown():
    app = start_app(book("flash_german", ["eins;one;1", "zwei;two;2"]))
    set_timer(app, "3")
    pump(app, 1.2)
    assert countdown_text(app) == "2", countdown_text(app)
    app["wrong_answer"]()                    # next card
    assert countdown_text(app) == "3", countdown_text(app)


def test_timer_chosen_while_back_side_shows():
    app = start_app(book("flash_german", ONE))
    app["turn_card"]()                       # back side
    set_timer(app, "1")
    assert countdown_text(app) == ""
    pump(app, 1.3)
    assert card(app)[0] == "Translation (2)"
    app["wrong_answer"]()                    # the next card does count down
    assert countdown_text(app) == "1", countdown_text(app)


def test_click_turns_card_both_ways_and_stops_countdown():
    app = start_app(book("flash_german", ONE))
    set_timer(app, "5")
    app["turn_card"]()
    assert card(app) == ("Translation (2)", "two"), card(app)
    assert countdown_text(app) == "" and app["countdown_job"] is None
    app["turn_card"]()
    assert card(app) == ("Foreign (2)", "zwei"), card(app)
    assert countdown_text(app) == ""         # turning back does not restart it


def test_click_event_on_canvas_turns_card():
    app = start_app(book("flash_german", ONE))
    canvas = app["canvas"]
    app["window"].update()
    canvas.event_generate("<Button-1>", x=400, y=263)
    app["window"].update()
    assert card(app) == ("Translation (2)", "two"), card(app)


def test_reverse_direction():
    app = start_app(book("flash_german", ONE))
    set_direction(app, "Translation -> Foreign")
    assert card(app) == ("Translation (2)", "two"), card(app)
    app["flip_card"]()
    assert card(app) == ("Foreign (2)", "zwei"), card(app)
    app["wrong_answer"]()
    assert card(app) == ("Translation (2)", "two"), card(app)


def test_direction_change_keeps_word_and_restarts_timer():
    app = start_app(book("flash_german", ["eins;one;1", "zwei;two;2", "drei;three;3"]))
    shown = app["foreign"]
    set_timer(app, "4")
    pump(app, 1.2)
    set_direction(app, "Translation -> Foreign")
    assert app["foreign"] == shown
    assert countdown_text(app) == "4", countdown_text(app)


def test_empty_card_ignores_clicks_and_timer():
    app = start_app(book("flash_german", []))
    set_timer(app, "1")
    app["turn_card"]()
    set_direction(app, "Translation -> Foreign")
    pump(app, 1.3)
    assert card(app) == ("No words left to learn", "Well done!"), card(app)
    assert countdown_text(app) == ""


def test_learning_last_word_stops_countdown():
    app = start_app(book("flash_german", ONE))
    set_timer(app, "1")
    app["remove_word"]()
    pump(app, 1.3)
    assert card(app) == ("No words left to learn", "Well done!"), card(app)
    assert countdown_text(app) == ""


# ------------------------------------------------ brackets and size ---

def note_text(app):
    return app["canvas"].itemcget(app["note"], "text")


def test_bracket_text_on_its_own_line_both_sides():
    app = start_app(book("flash_english", ["to hate (I hate pink);nenavidiet (nenavidim ruzovu);Unit 1"]))
    assert card(app) == ("Foreign (Unit 1)", "to hate"), card(app)
    assert note_text(app) == "(I hate pink)", note_text(app)
    app["flip_card"]()
    assert card(app) == ("Translation (Unit 1)", "nenavidiet"), card(app)
    assert note_text(app) == "(nenavidim ruzovu)", note_text(app)
    assert app["foreign"] == "to hate (I hate pink)"      # the saved word is unchanged
    app["remove_word"]()
    assert card(app) == ("No words left to learn", "Well done!"), card(app)


def test_window_fits_laptop_screen():
    app = start_app(book("flash_english", ["to hate (I hate pink);x;Unit 1"]))
    app["window"].update()
    assert app["window"].winfo_height() <= 700, app["window"].winfo_height()
    assert (app["CARD_WIDTH"], app["CARD_HEIGHT"]) == (600, 395), (app["CARD_WIDTH"], app["CARD_HEIGHT"])


def test_window_starts_centered():
    app = start_app(book("flash_english", ["x;y;1"]))
    window = app["window"]
    window.update()
    left, top, right, bottom = app["work_area"]()
    assert right > left and bottom > top, (left, top, right, bottom)
    middle_x = window.winfo_x() + window.winfo_width() / 2
    middle_y = window.winfo_y() + window.winfo_height() / 2
    assert abs(middle_x - (left + right) / 2) <= 20, (middle_x, left, right)
    assert abs(middle_y - (top + bottom) / 2) <= 40, (middle_y, top, bottom)


# ------------------------------------------ without a console window ---

def test_launcher_starts_the_app():
    app = start_app(book("flash_german", ["eins;one;1"]), entry="Flashcards.pyw")
    assert card(app) == ("Foreign (1)", "eins"), card(app)
    assert not errors(), errors()


def test_launcher_shows_why_app_cannot_start():
    saved = sys.modules["gspread"]
    sys.modules["gspread"] = None              # as if gspread were not installed
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            start_app(book("flash_german", ["eins;one;1"]), entry="Flashcards.pyw")
            raise AssertionError("the launcher should have stopped")
    except KeyError:                           # the launcher has no app to return
        pass
    finally:
        sys.modules["gspread"] = saved
    assert errors() and "could not start" in errors()[0] and "pip install -r requirements.txt" in errors()[0], errors()


def test_unexpected_error_in_a_button_is_shown():
    app = start_app(book("flash_german", ["eins;one;1"]))
    app["window"].after(0, lambda: 1 / 0)      # any error inside a Tk callback
    with contextlib.redirect_stderr(io.StringIO()) as printed:
        app["window"].update()
    assert errors() and "ZeroDivisionError" in errors()[0], errors()
    assert "Traceback" in printed.getvalue()   # still printed when there is a console
    assert card(app) == ("Foreign (1)", "eins"), card(app)


def test_split_brackets_rules():
    app = start_app(book("flash_english", ["x;y;1"]))
    split = app["split_brackets"]
    assert split("economy (The economy is the world of money)") == ("economy", "(The economy is the world of money)")
    assert split("wohl") == ("wohl", "")
    assert split("a (b) (c)") == ("a", "(b)\n(c)")
    assert split("(only brackets)") == ("(only brackets)", "")
    assert split("x(y)") == ("x(y)", "")                     # no space before the bracket: one line
    assert split("Lass(t) los!") == ("Lass(t) los!", "")
    assert split("Lass(t) los! (Let go!)") == ("Lass(t) los!", "(Let go!)")
    assert split("a (b)(c) (d)") == ("a", "(b)(c)\n(d)")
    assert split("  wohl  (well)  ") == ("wohl", "(well)")


def test_title_word_note_stacked_with_blank_rows():
    app = start_app(book("flash_english", ["economy (The economy is the world of money);ekonomika;Unit 5"]))
    canvas, gap = app["canvas"], app["BLANK_ROW"]
    t, w, n = (canvas.bbox(app[name]) for name in ("title", "word", "note"))
    assert w[1] - t[3] >= gap - 1, (t, w, gap)          # blank row after the title
    assert n[1] - w[3] >= gap - 1, (w, n, gap)          # blank row between word and bracket text
    assert t[1] >= app["TEXT_TOP"], (t, app["TEXT_TOP"])  # below the countdown
    assert n[3] <= app["CARD_HEIGHT"] - 20, (n, app["CARD_HEIGHT"])
    word_size = app["WORD_FONT"][1]
    note_size = app["NOTE_FONT"][1]
    assert note_size < word_size, (note_size, word_size)


def test_plain_word_has_no_note_and_is_centred():
    app = start_app(book("flash_english", ["wohl;dobre;1"]))
    assert note_text(app) == ""
    canvas = app["canvas"]
    t, w = canvas.bbox(app["title"]), canvas.bbox(app["word"])
    middle = (t[1] + w[3]) / 2
    assert abs(middle - app["CARD_HEIGHT"] / 2) <= 3, (middle, app["CARD_HEIGHT"])


def test_scope_button_switches_and_reloads_groups():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1", "cat;macka;animals"])
    app = start_app(g)
    button = app["scope_button"]
    assert button.cget("text") == "Words to learn", button.cget("text")
    assert group_menu(app) == ["(all)", "1"], group_menu(app)
    button.invoke()
    assert app["selected_scope"].get() == "All Words" and button.cget("text") == "All Words"
    assert group_menu(app) == ["(all)", "1", "animals"], group_menu(app)
    button.invoke()
    assert button.cget("text") == "Words to learn"
    assert group_menu(app) == ["(all)", "1"], group_menu(app)


def test_direction_button_switches_and_reloads_groups():
    g = book("flash_german", all_=[])
    g.sheets.append(learn_tab(["eins;one;1;yes;", "zwei;two;2;;"]))
    app = start_app(g)
    button = app["direction_button"]
    assert button.cget("text") == F2T, button.cget("text")
    assert group_menu(app) == ["(all)", "2"], group_menu(app)
    button.invoke()
    assert app["selected_direction"].get() == T2F and button.cget("text") == T2F
    assert group_menu(app) == ["(all)", "1", "2"], group_menu(app)
    assert card(app)[0].startswith("Translation"), card(app)
    button.invoke()
    assert button.cget("text") == F2T
    assert group_menu(app) == ["(all)", "2"], group_menu(app)
    assert card(app) == ("Foreign (2)", "zwei"), card(app)


def test_empty_card_text_hints_at_other_direction():
    app = start_app(book("flash_english", ["x (y);z;1"]))
    app["remove_word"]()
    assert card(app) == ("No words left to learn", "Well done!"), card(app)
    assert note_text(app) == "(More to learn in the other Direction)", note_text(app)
    set_direction(app, T2F)
    assert card(app) == ("Translation (1)", "z"), card(app)
    app["remove_word"]()
    assert card(app) == ("No words left to learn", "Well done!"), card(app)
    assert note_text(app) == ""


# ------------------------------------------ learned in both directions ---

def test_each_direction_has_its_own_words_and_groups():
    g = book("flash_german", all_=[])
    g.sheets.append(learn_tab(["eins;one;1;yes;", "zwei;two;2;;yes", "drei;three;2;;"]))
    app = start_app(g)
    assert group_menu(app) == ["(all)", "2"], group_menu(app)
    assert sorted(app["current_words"]()["foreign"]) == ["drei", "zwei"]
    set_direction(app, T2F)
    assert group_menu(app) == ["(all)", "1", "2"], group_menu(app)
    assert sorted(app["current_words"]()["foreign"]) == ["drei", "eins"]
    set_scope(app, "All Words")                # every word, whatever is learned
    assert group_menu(app) == ["(all)", "1", "2"], group_menu(app)
    assert len(app["current_words"]()) == 3


def test_direction_change_skips_word_learned_that_way():
    g = book("flash_german", all_=[])
    g.sheets.append(learn_tab(["eins;one;1;;yes", "zwei;two;2;;"]))
    app = start_app(g)
    app["choose_group"]("1")
    assert card(app) == ("Foreign (1)", "eins"), card(app)
    set_direction(app, T2F)                    # eins is learned this way already
    assert app["selected_level"].get() == "(all)"
    assert group_menu(app) == ["(all)", "2"], group_menu(app)
    assert card(app) == ("Translation (2)", "two"), card(app)
    assert not [m for kind, m in dialogs if kind == "info"], dialogs


def test_tab_without_learned_columns_gets_them():
    g = book("flash_german", all_=["eins;one;1", "zwei;two;1"])
    g.sheets.append(FakeSheet("words_to_learn", [HEADER, ["eins", "one", "1"], ["zwei", "two", "1"]], col_count=3))
    app = start_app(g)
    assert len(app["current_words"]()) == 2
    show(app, "eins", "1")
    app["remove_word"]()
    tab = g.tab("words_to_learn")
    assert tab.get_all_values()[0] == LEARN_HEADER, tab.get_all_values()[0]
    assert marks(tab) == {("eins", "1"): ("yes", ""), ("zwei", "1"): ("", "")}, marks(tab)
    assert tab.col_count == 5


def test_yes_in_any_case_counts_other_text_does_not():
    g = book("flash_german", all_=[])
    g.sheets.append(learn_tab(["a;1;1; YES ;", "b;2;1;Yes;", "c;3;1;no;", "d;4;1;x;"]))
    app = start_app(g)
    assert sorted(app["current_words"]()["foreign"]) == ["c", "d"]
    show(app, "c", "1")
    app["remove_word"]()
    assert marks(g.tab("words_to_learn")) == {("a", "1"): ("yes", ""), ("b", "1"): ("yes", ""),
                                              ("c", "1"): ("yes", ""), ("d", "1"): ("", "")}


def test_archive_gets_only_the_words():
    g = book("flash_german", all_=[])
    g.sheets.append(learn_tab(["eins;one;1;yes;"]))
    start_app(g)
    tab = g.tab("words_to_learn_all")
    assert tab.get_all_values() == [HEADER, ["eins", "one", "1"]], tab.get_all_values()


def test_wrong_in_all_words_clears_only_this_direction():
    g = book("flash_german", all_=["eins;one;1"])
    g.sheets.append(learn_tab(["eins;one;1;yes;"]))
    app = start_app(g)
    set_scope(app, "All Words")
    on_card(app, "eins", "one", "1")
    app["wrong_answer"]()                      # forgotten Foreign -> Translation
    assert marks(g.tab("words_to_learn")) == {("eins", "1"): ("", "")}, marks(g.tab("words_to_learn"))
    before = g.tab("words_to_learn").updates
    set_direction(app, T2F)
    on_card(app, "eins", "one", "1")
    app["wrong_answer"]()                      # still to learn this way: nothing to save
    assert g.tab("words_to_learn").updates == before


# ------------------------------------------ hand edits while the app runs ---

def edited_by_hand(sheet, rows):
    """The words_to_learn tab as someone has just changed it in the browser:
    'foreign;translation;level;F2T;T2F' rows."""
    sheet.grid = [list(LEARN_HEADER)] + [r.split(";") for r in rows]


def test_word_added_by_hand_survives_a_save():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1"])
    app = start_app(g)
    edited_by_hand(g.tab("words_to_learn"), ["eins;one;1;;", "drei;three;Unit 3;;"])
    show(app, "eins", "1")
    app["remove_word"]()                       # green OK: saved on top of the new word
    assert g.tab("words_to_learn").words() == ["eins;one;1", "drei;three;Unit 3"], g.tab("words_to_learn").words()
    assert marks(g.tab("words_to_learn")) == {("eins", "1"): ("yes", ""),
                                              ("drei", "Unit 3"): ("", "")}, marks(g.tab("words_to_learn"))
    assert sorted(app["df_learn"]["foreign"]) == ["drei", "eins"], app["df_learn"]["foreign"].tolist()
    assert group_menu(app) == ["(all)", "Unit 3"], group_menu(app)   # the new level is offered
    assert card(app) == ("Foreign (Unit 3)", "drei"), card(app)      # and its word is shown
    assert g.tab("words_to_learn_all").words() == ["eins;one;1"]     # a save leaves the archive alone


def test_marks_edited_by_hand_survive_a_save():
    g = book("flash_german", all_=[])
    g.sheets.append(learn_tab(["eins;one;1;;", "zwei;two;1;yes;", "drei;three;1;;"]))
    app = start_app(g)
    # in the browser: zwei put back to learn, drei marked as learned
    edited_by_hand(g.tab("words_to_learn"), ["eins;one;1;;", "zwei;two;1;;", "drei;three;1;yes;"])
    show(app, "eins", "1")
    app["remove_word"]()
    assert marks(g.tab("words_to_learn")) == {("eins", "1"): ("yes", ""), ("zwei", "1"): ("", ""),
                                              ("drei", "1"): ("yes", "")}, marks(g.tab("words_to_learn"))
    assert sorted(app["df_learn"]["foreign"]) == ["drei", "eins", "zwei"], app["df_learn"]["foreign"].tolist()
    assert card(app)[1] == "zwei", card(app)   # the only one left to learn this way


def test_word_deleted_by_hand_is_not_put_back():
    g = book("flash_german", ["eins;one;1", "zwei;two;2"], all_=["eins;one;1", "zwei;two;2"])
    app = start_app(g)
    before = g.tab("words_to_learn").updates
    edited_by_hand(g.tab("words_to_learn"), ["zwei;two;2;;"])   # eins deleted in the browser
    show(app, "eins", "1")
    app["remove_word"]()                       # nothing to mark: nothing to write either
    assert g.tab("words_to_learn").updates == before
    assert g.tab("words_to_learn").words() == ["zwei;two;2"], g.tab("words_to_learn").words()
    assert not errors(), errors()
    assert app["df_learn"]["foreign"].tolist() == ["zwei"]
    assert card(app) == ("Foreign (2)", "zwei"), card(app)


def test_word_readded_by_hand_is_not_added_twice():
    g = book("flash_german", [], all_=["eins;one;1"])
    app = start_app(g)
    set_scope(app, "All Words")
    before = g.tab("words_to_learn").updates
    edited_by_hand(g.tab("words_to_learn"), ["eins;one;1;;"])   # typed back in the browser
    on_card(app, "eins", "one", "1")
    app["wrong_answer"]()                      # X: it is on the list again already
    assert g.tab("words_to_learn").updates == before
    assert g.tab("words_to_learn").words() == ["eins;one;1"], g.tab("words_to_learn").words()
    assert len(app["df_learn"]) == 1
    assert not errors(), errors()


def test_read_failure_before_a_save_shows_the_error():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1"])
    app = start_app(g)
    before = g.tab("words_to_learn").updates
    g.tab("words_to_learn").fail_read = True
    show(app, "eins", "1")
    app["remove_word"]()
    assert errors() and "could not be saved" in errors()[0], errors()
    assert g.tab("words_to_learn").updates == before
    assert len(app["df_learn"]) == 1 and (app["df_learn"][F2T] == "").all()
    # the same for a first row that no longer names the columns
    g.tab("words_to_learn").fail_read = False
    g.tab("words_to_learn").grid = [["word", "meaning", "level"], ["eins", "one", "1"]]
    app["remove_word"]()
    assert "could not be saved" in errors()[-1] and "foreign" in errors()[-1], errors()
    assert g.tab("words_to_learn").updates == before
    assert (app["df_learn"][F2T] == "").all()


def test_tab_deleted_by_hand_is_recreated_on_save():
    g = book("flash_german", all_=["eins;one;1"])
    g.sheets.append(learn_tab(["eins;one;1;yes;"]))
    app = start_app(g)
    set_scope(app, "All Words")
    g.sheets = [s for s in g.sheets if s.title != "words_to_learn"]  # deleted in the browser
    on_card(app, "eins", "one", "1")
    app["wrong_answer"]()                      # X: forgotten again, back on the list
    assert g.tab("words_to_learn").get_all_values()[0] == LEARN_HEADER
    assert g.tab("words_to_learn").words() == ["eins;one;1"], g.tab("words_to_learn").words()
    assert marks(g.tab("words_to_learn")) == {("eins", "1"): ("", "yes")}, marks(g.tab("words_to_learn"))
    assert not errors(), errors()


def test_tab_cleared_by_hand_counts_as_empty():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1"])
    app = start_app(g)
    g.tab("words_to_learn").grid = []          # everything deleted in the browser, header too
    before = g.tab("words_to_learn").updates
    show(app, "eins", "1")
    app["remove_word"]()                       # like a word deleted by hand: nothing to save
    assert not errors(), errors()
    assert g.tab("words_to_learn").updates == before
    assert card(app) == ("No words left to learn", "Well done!"), card(app)


def test_level_with_leading_zero_matches_what_is_saved():
    g = book("flash_german", ["eins;one;01", "zwei;two;01"], all_=["eins;one;01", "zwei;two;01"])
    app = start_app(g)
    assert group_menu(app) == ["(all)", "1"], group_menu(app)
    level = app["df_learn"]["level"][0]        # the level the cards use
    show(app, "eins", level)
    app["remove_word"]()                       # saves the level as the number 1
    show(app, "zwei", level)
    app["remove_word"]()                       # must still find zwei in the tab
    assert marks(g.tab("words_to_learn")) == {("eins", "1"): ("yes", ""),
                                              ("zwei", "1"): ("yes", "")}, marks(g.tab("words_to_learn"))


def test_green_ok_reads_the_tab_once_and_writes_once():
    g = book("flash_german", ["eins;one;1", "zwei;two;1"], all_=["eins;one;1", "zwei;two;1"])
    app = start_app(g)
    learn, archive = g.tab("words_to_learn"), g.tab("words_to_learn_all")
    archive_before = (archive.reads, archive.updates)
    learn.reads, learn.updates = 0, 0
    show(app, "eins", "1")
    app["remove_word"]()
    assert (learn.reads, learn.updates) == (1, 1), (learn.reads, learn.updates)
    assert (archive.reads, archive.updates) == archive_before   # never touched by a save


def test_wrong_in_all_words_still_to_learn_reads_nothing():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1"])
    app = start_app(g)
    set_scope(app, "All Words")
    learn = g.tab("words_to_learn")
    learn.reads, learn.updates = 0, 0
    on_card(app, "eins", "one", "1")
    app["wrong_answer"]()                      # still to learn this way: no save needed
    assert (learn.reads, learn.updates) == (0, 0), (learn.reads, learn.updates)


# ------------------------------------------------- clicks during a save ---

def test_double_click_on_ok_answers_only_one_card():
    g = book("flash_german", ["eins;one;1", "zwei;two;1"], all_=["eins;one;1", "zwei;two;1"])
    app = start_app(g)
    learn, ok = g.tab("words_to_learn"), app["right_button"]
    app["window"].update()
    write = learn.update

    def write_while_clicked_again(values, range_name=None, raw=True):
        learn.update = write
        write(values, range_name, raw)
        # the second click of a double-click comes in while the app still waits for the sheet
        for event in ("<Enter>", "<ButtonPress-1>", "<ButtonRelease-1>"):
            ok.event_generate(event, when="tail")

    learn.update = write_while_clicked_again
    show(app, "eins", "1")
    ok.invoke()                                # the first click
    app["window"].update()                     # the clicks that came in meanwhile, then idle tasks
    assert list(marks(learn).values()).count(("yes", "")) == 1, marks(learn)
    assert str(ok["state"]) == "normal"        # OK works again for the next card


def run_all():
    tests = [(name, fn) for name, fn in globals().items() if name.startswith("test_") and callable(fn)]
    passed = sum(check(name, fn) for name, fn in tests)
    print(f"\n{passed} of {len(tests)} tests passed")
    return passed == len(tests)


if __name__ == "__main__":
    sys.exit(0 if run_all() else 1)
