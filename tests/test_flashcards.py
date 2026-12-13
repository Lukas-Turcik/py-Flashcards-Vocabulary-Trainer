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
import threading
import time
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
        self.fail = False       # every write fails
        self.fail_read = False  # every read fails
        self.fail_once = False  # the next write fails, the one after works
        self.deleted = False    # deleted in the browser: the API cannot find it by its name any more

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
        if self.deleted:
            raise Exception(f"Unable to parse range: '{self.title}'")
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
        if self.deleted:
            raise Exception(f"Unable to parse range: '{self.title}'")
        if self.fail or self.fail_once:
            self.fail_once = False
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
        self.lookups = 0        # how often the app looked a tab up by its name

    def worksheets(self, exclude_hidden=False):
        return list(self.sheets)

    def worksheet(self, title):
        self.lookups += 1
        return self.tab(title)

    def tab(self, title):
        for sheet in self.sheets:
            if sheet.title == title:
                return sheet
        raise WorksheetNotFound(title)

    def fetch_sheet_metadata(self, params=None):
        """
        Every tab with its cells, as the API gives it with includeGridData: an empty
        cell is {}, and every row of the grid is there, also the empty ones.
        """
        assert params and params.get("includeGridData") == "true", params
        sheets = []
        for sheet in self.sheets:
            if sheet.fail_read:
                raise ConnectionError("no internet (simulated)")
            sheet.reads += 1
            rows = [{"values": [{"formattedValue": c} if c != "" else {} for c in r]} for r in sheet.grid]
            sheets.append({"properties": {"title": sheet.title}, "data": [{"rowData": rows} if rows else {}]})
        return {"sheets": sheets}

    def opened(self):
        """The app opens this file (by its key)."""
        return self

    def add_worksheet(self, title, rows, cols, index=None):
        assert all(s.title != title for s in self.sheets), f"tab {title} exists already"
        sheet = FakeSheet(title, row_count=rows, col_count=cols)
        self.sheets.append(sheet)
        return sheet


class FakeHTTPClient:
    def __init__(self, books):
        self.books = books

    def fetch_sheet_metadata(self, id, params=None):
        return self.books[id].fetch_sheet_metadata(params)


class FakeClient:
    def __init__(self, books):
        self.books = {f"id{i:08d}": book for i, book in enumerate(books)}
        for key, book in self.books.items():
            book.id, book.client = key, None
        self.http_client = FakeHTTPClient(self.books)

    def list_spreadsheet_files(self, title=None, folder_id=None):
        return [{"id": key, "name": book.title} for key, book in self.books.items()]

    def open_by_key(self, key):
        return self.books[key].opened()


def Worksheet(spreadsheet, properties, spreadsheet_id=None, client=None):
    """A tab, made from what fetch_sheet_metadata() says of it, as Spreadsheet.worksheets() does."""
    return spreadsheet.tab(properties["title"])


state = {"client": None, "auth_error": None}


def service_account(filename=None, scopes=None, http_client=None):
    assert os.path.exists(filename), filename
    if state["auth_error"]:
        raise state["auth_error"]
    return state["client"]


fake = types.ModuleType("gspread")
fake.WorksheetNotFound = WorksheetNotFound
fake.Worksheet = Worksheet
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


def start_app(*books, key=True, auth_error=None, entry="main.py", settings=None):
    """
    Start a fresh copy of the app on the given fake Google Sheets; returns its globals.
    entry="Flashcards.pyw" starts it the way a double-click on the launcher does.
    settings is what an earlier run left in settings.json: a dict, or raw text.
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
    if settings is not None:
        with open(os.path.join(work, "settings.json"), "w", encoding="utf-8") as fh:
            fh.write(settings if isinstance(settings, str) else json.dumps(settings))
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
    app = App(ns["get_word"].__globals__)
    windows.append(app["window"])
    return app


class App:
    """
    The globals of a started app. remove_word and wrong_answer, called through it, also
    wait until the save they started has finished, like someone who looks at the sheet
    only afterwards. app.ns[...] gives the plain functions, which do not wait.
    """
    WAITING = ("remove_word", "wrong_answer")

    def __init__(self, ns):
        self.ns = ns

    def __getitem__(self, name):
        value = self.ns[name]
        if name not in self.WAITING:
            return value

        def answer_and_wait():
            value()
            self.ns["wait_for_saves"]()
        return answer_and_wait

    def __setitem__(self, name, value):
        self.ns[name] = value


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


def show(app, foreign, level, file=None):
    """Put a word on the card; its file is the (first) loaded one unless given."""
    app["foreign"] = foreign
    app["chosen_level"] = level
    app["chosen_file"] = file or next(iter(app["books"]), "")


def group_menu(app):
    """The Level/Group list as it opens: '(all)', then the levels."""
    return ["(all)"] + app["level_list"].options


def choose_files(app, *names):
    """Tick these source files and close the list."""
    app["file_list"].choose(list(names))


def choose_groups(app, *groups):
    """Tick these levels/groups and close the list."""
    app["level_list"].choose(list(groups))


def chosen_groups(app):
    return app["level_list"].get()


def new_words_to_copy(app):
    """How many words loading the files again would copy to words_to_learn_all."""
    return sum(app["copy_new_words"](app["books"][name], app["learn_lists"][name], app["all_lists"][name])[1]
               for name in app["books"])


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
    assert app["file_list"].get() == ["english"]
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


def slow_reads(*books, seconds=0.1):
    """Make every read of these files take a while, as over the internet."""
    for b in books:
        def slow_read(params=None, read=b.fetch_sheet_metadata):
            time.sleep(seconds)
            return read(params)
        b.fetch_sheet_metadata = slow_read


@contextlib.contextmanager
def watching_the_window(also=None):
    """
    Note how the window looks each time the app lets it draw itself while starting:
    (shown, busy, texts on the card and the counter below it). also(window) runs then too.
    """
    seen, update = [], tkinter.Misc.update

    def watched_update(self):
        canvas = next(w for w in self.winfo_children() if isinstance(w, tkinter.Canvas))
        texts = [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]
        texts += [w.cget("text") for w in self.winfo_children() if isinstance(w, tkinter.Label)]  # the counter
        seen.append((self.winfo_ismapped(), int(self.tk.call("tk", "busy", "status", self)), texts))
        if also:
            also(self)
        update(self)
    tkinter.Misc.update = watched_update
    try:
        yield seen
    finally:
        tkinter.Misc.update = update


def test_window_shows_and_is_busy_while_the_words_load():
    g = book("flash_german", ["eins;one;1"])
    slow_reads(g)
    with watching_the_window() as seen:
        app = start_app(g)
    loading = [(shown, busy) for shown, busy, texts in seen if "Loading your words..." in texts]
    assert (1, 0) in loading, seen             # shown at once, before the imports
    assert (1, 1) in loading, seen             # busy while the files load: no clicks taken
    assert int(app["window"].tk.call("tk", "busy", "status", app["window"])) == 0   # clicks taken again
    assert card(app) == ("Foreign (1)", "eins"), card(app)
    assert not errors(), errors()


def test_files_are_opened_and_read_at_the_same_time():
    g, e = book("flash_german", ["eins;one;1"], all_=["eins;one;1"]), book("flash_english", ["cat;macka;1"])
    together = threading.Barrier(4, timeout=5)  # 2 files: each opened and read
    for b in (g, e):
        def waiting_read(params=None, read=b.fetch_sheet_metadata):
            together.wait()                    # stuck here if not all four calls are under way at once
            return read(params)

        def waiting_open(open_book=b.opened):
            together.wait()
            return open_book()
        b.fetch_sheet_metadata, b.opened = waiting_read, waiting_open
    app = start_app(g, e, settings={"source_files": ["(all)"]})
    assert not errors(), errors()
    assert sorted(app["books"]) == ["english", "german"], list(app["books"])
    assert sorted(app["df_learn"]["foreign"]) == ["cat", "eins"]


def test_closing_the_window_while_the_words_load_ends_the_app():
    g = book("flash_german", ["eins;one;1"])
    slow_reads(g)

    def close_when_busy(window):
        if int(window.tk.call("tk", "busy", "status", window)):
            window.tk.call(window.wm_protocol("WM_DELETE_WINDOW"))   # the window's close button
    with watching_the_window(also=close_when_busy):
        try:
            start_app(g)
            raise AssertionError("the app should have ended")
        except SystemExit:
            pass
    assert not errors(), errors()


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
    assert new_words_to_copy(app) == 0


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


def test_tab_read_in_one_call_reads_like_get_all_values():
    app = start_app(book("flash_german", ["eins;one;1"]))
    rows_of = app["rows_of"]
    text = lambda t: {"formattedValue": t}
    tab = {"data": [{"rowData": [{"values": [text("foreign"), text("translation"), text("level"), {}]},
                                 {"values": [text("eins"), {}, text("1")]},   # an empty cell inside a row
                                 {},                                          # a blank row in between
                                 {"values": [text("zwei"), text("two")]},
                                 {"values": [{}, {}, {}]},                    # formatted only, at the end
                                 {}]}]}
    assert rows_of(tab) == [["foreign", "translation", "level"], ["eins", "", "1"], ["", "", ""],
                            ["zwei", "two", ""]], rows_of(tab)
    assert rows_of({"properties": {"title": "x"}}) == [] and rows_of({"data": [{}]}) == []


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
    choose_files(app, "german")
    assert card(app)[1] == "eins", card(app)
    app["remove_word"]()
    assert card(app) == ("No words left to learn", "Well done!"), card(app)
    assert str(app["right_button"]["state"]) == "disabled"
    choose_files(app, "english")
    assert card(app) == ("Foreign (2)", "cat"), card(app)
    assert str(app["right_button"]["state"]) == "normal"
    assert str(app["wrong_button"]["state"]) == "normal"


def test_selected_level_empties_falls_back():
    g = book("flash_german", ["eins;one;1", "zwei;two;1", "drei;three;2"])
    app = start_app(g)
    choose_groups(app, "1")
    app["remove_word"]()
    app["remove_word"]()
    infos = [m for kind, m in dialogs if kind == "info"]
    assert infos and "No words left to learn in '1' (Foreign -> Translation)" in infos[-1], dialogs
    assert chosen_groups(app) == ["(all)"]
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
    assert chosen_groups(app) == ["(all)"]


def test_choosing_a_group_shows_its_card_now():
    app = start_app(book("flash_german", GROUPS))
    choose_groups(app, "animals")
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
    app["load_files"](["german"])              # loaded again from the sheet
    app["start_cards"]()
    assert group_menu(app) == ["(all)", "1", "2", "10", "animals", "Colors"], group_menu(app)
    assert len(app["df_learn"]) == 7
    assert len(app["current_words"]()) == 6                # cat is learned this way
    assert new_words_to_copy(app) == 0


# --------------------------------------------------------------- scope ---

def test_scope_all_words_uses_archive_tab():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1", "cat;macka;animals", "zwei;two;2"])
    app = start_app(g)
    assert group_menu(app) == ["(all)", "1"], group_menu(app)
    set_scope(app, "All Words")
    assert group_menu(app) == ["(all)", "1", "2", "animals"], group_menu(app)
    choose_groups(app, "animals")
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
    choose_groups(app, "1")
    choose_files(app, "german")
    assert chosen_groups(app) == ["1"]         # german has level 1 too: kept
    choose_groups(app, "animals")
    choose_files(app, "english")
    assert chosen_groups(app) == ["(all)"], chosen_groups(app)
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


def on_card(app, foreign, translation, level, file=None):
    app["foreign"], app["translation"], app["chosen_level"] = foreign, translation, level
    app["chosen_file"] = file or next(iter(app["books"]), "")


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


def test_wrong_in_all_words_save_fails_takes_it_back():
    g = book("flash_german", ["eins;one;1"], all_=ARCHIVE)
    app = start_app(g)
    set_scope(app, "All Words")
    on_card(app, "cat", "macka", "animals")
    g.tab("words_to_learn").fail = True
    app["wrong_answer"]()
    assert errors() and "could not be put back" in errors()[-1], errors()
    assert len(app["df_learn"]) == 1           # cat is not on the list after all
    assert g.tab("words_to_learn").words() == ["eins;one;1"]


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
    choose_groups(app, "1")
    assert card(app) == ("Foreign (1)", "eins"), card(app)
    set_direction(app, T2F)                    # eins is learned this way already
    assert chosen_groups(app) == ["(all)"]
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
    deleted = g.tab("words_to_learn")          # deleted in the browser
    g.sheets.remove(deleted)
    deleted.deleted = True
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


def test_green_ok_reads_once_and_writes_once_without_a_look_up():
    g = book("flash_german", ["eins;one;1", "zwei;two;1"], all_=["eins;one;1", "zwei;two;1"])
    app = start_app(g)
    learn, archive = g.tab("words_to_learn"), g.tab("words_to_learn_all")
    archive_before = (archive.reads, archive.updates)
    learn.reads, learn.updates, lookups = 0, 0, g.lookups
    show(app, "eins", "1")
    app["remove_word"]()
    assert (learn.reads, learn.updates) == (1, 1), (learn.reads, learn.updates)
    assert g.lookups == lookups                # the tab kept from loading is used
    assert (archive.reads, archive.updates) == archive_before   # never touched by a save


def test_save_writes_only_the_rows_in_use():
    g = book("flash_german", all_=[])
    g.sheets.append(learn_tab(["eins;one;1;;yes", "zwei;two;1;;", "drei;three;1;;"]))
    app = start_app(g)
    learn = g.tab("words_to_learn")
    assert learn.row_count == 1000
    show(app, "eins", "1")
    app["remove_word"]()                       # learned both ways: it leaves the list
    assert len(learn.last_values) == 4, len(learn.last_values)   # header, 2 words, 1 row blanked
    assert learn.words() == ["zwei;two;1", "drei;three;1"], learn.words()


def test_tab_changed_by_hand_is_looked_up_again():
    g = book("flash_german", ["eins;one;1", "zwei;two;1"], all_=["eins;one;1", "zwei;two;1"])
    app = start_app(g)
    learn, lookups = g.tab("words_to_learn"), g.lookups
    learn.fail_once = True                     # say, rows deleted in the browser: the kept tab is out of date
    show(app, "eins", "1")
    app["remove_word"]()
    assert not errors(), errors()
    assert g.lookups == lookups + 1            # looked up again, and the save tried once more
    assert marks(learn)[("eins", "1")] == ("yes", ""), marks(learn)


def test_wrong_in_all_words_still_to_learn_reads_nothing():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1"])
    app = start_app(g)
    set_scope(app, "All Words")
    learn = g.tab("words_to_learn")
    learn.reads, learn.updates = 0, 0
    on_card(app, "eins", "one", "1")
    app["wrong_answer"]()                      # still to learn this way: no save needed
    assert (learn.reads, learn.updates) == (0, 0), (learn.reads, learn.updates)


# ------------------------------------------------- saving in the background ---

def slow_writes(sheet):
    """Hold every write to this tab until the returned event is set."""
    go_on, write = threading.Event(), sheet.update

    def held_write(values, range_name=None, raw=True):
        assert go_on.wait(10), "the test never let the write through"
        write(values, range_name, raw)
    sheet.update = held_write
    return go_on


def test_next_card_shows_before_the_save_finishes():
    g = book("flash_german", ["eins;one;1", "zwei;two;1"], all_=["eins;one;1", "zwei;two;1"])
    app = start_app(g)
    learn = g.tab("words_to_learn")
    go_on = slow_writes(learn)
    show(app, "eins", "1")
    app.ns["remove_word"]()                    # returns while the sheet is still being written
    assert card(app) == ("Foreign (1)", "zwei"), card(app)
    assert app["df_learn"].set_index("foreign").loc["eins", F2T] == "yes"   # counts as learned at once
    assert str(app["right_button"]["state"]) == "normal"
    assert learn.updates == 0
    go_on.set()
    app["wait_for_saves"]()
    assert marks(learn) == {("eins", "1"): ("yes", ""), ("zwei", "1"): ("", "")}, marks(learn)
    assert not errors(), errors()


def test_quick_answers_are_saved_one_after_another():
    words = ["eins;one;1", "zwei;two;1", "drei;three;1"]
    g = book("flash_german", words, all_=words)
    app = start_app(g)
    learn = g.tab("words_to_learn")
    learn.reads, learn.updates = 0, 0
    go_on = slow_writes(learn)
    for word in ("eins", "zwei", "drei"):      # three cards answered before the first save is through
        show(app, word, "1")
        app.ns["remove_word"]()
    assert card(app) == ("No words left to learn", "Well done!"), card(app)
    go_on.set()
    app["wait_for_saves"]()
    assert (learn.reads, learn.updates) == (3, 3), (learn.reads, learn.updates)   # each save reads first
    assert set(marks(learn).values()) == {("yes", "")}, marks(learn)


def test_failed_save_brings_the_last_word_back():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1"])
    app = start_app(g)
    g.tab("words_to_learn").fail = True
    app["remove_word"]()                       # the card said 'No words left' until the save failed
    assert errors() and "could not be saved" in errors()[0], errors()
    assert card(app) == ("Foreign (1)", "eins"), card(app)
    assert str(app["right_button"]["state"]) == "normal"


def test_double_click_on_ok_answers_only_one_card():
    g = book("flash_german", ["eins;one;1", "zwei;two;1"], all_=["eins;one;1", "zwei;two;1"])
    app = start_app(g)
    learn, ok = g.tab("words_to_learn"), app["right_button"]
    show(app, "eins", "1")
    ok.invoke()                                # the first click: the next card shows at once
    ok.invoke()                                # the second click of the double-click lands on it
    app["wait_for_saves"]()
    assert list(marks(learn).values()).count(("yes", "")) == 1, marks(learn)
    time.sleep(app["DOUBLE_CLICK_PAUSE"])
    ok.invoke()                                # a click a moment later answers the next card
    app["wait_for_saves"]()
    assert list(marks(learn).values()).count(("yes", "")) == 2, marks(learn)


def test_closing_waits_for_the_saves():
    g = book("flash_german", ["eins;one;1", "zwei;two;1"], all_=["eins;one;1", "zwei;two;1"])
    app = start_app(g)
    learn = g.tab("words_to_learn")
    show(app, "eins", "1")
    app.ns["remove_word"]()
    app["close_app"]()                         # the window's X
    assert marks(learn)[("eins", "1")] == ("yes", ""), marks(learn)
    try:
        app["window"].winfo_exists()
        closed = False
    except tkinter.TclError:
        closed = True
    assert closed


# --------------------------------------------- several files and levels ---

GERMAN = ["eins;one;1", "hund;dog;animals"]
ENGLISH = ["one;jeden;1", "cat;macka;animals"]


def two_files():
    """german and english, both ticked."""
    g, e = book("flash_german", GERMAN, all_=GERMAN), book("flash_english", ENGLISH, all_=ENGLISH)
    app = start_app(g, e)
    choose_files(app, "english", "german")
    return app, g, e


def test_two_files_mix_their_words_and_levels():
    app, g, e = two_files()
    assert sorted(app["books"]) == ["english", "german"]
    assert sorted(app["df_learn"]["foreign"]) == ["cat", "eins", "hund", "one"]
    assert group_menu(app) == ["(all)", "1", "animals"], group_menu(app)   # level 1 of both: one entry
    assert app["file_list"].text.get() == "english, german"
    seen = set()
    for _ in range(40):
        app["get_word"]()
        seen.add((app["chosen_file"], app["foreign"]))
        assert card(app) == (f"Foreign ({app['chosen_file']}, {app['chosen_level']})", app["foreign"]), card(app)
    assert seen == {("english", "one"), ("english", "cat"), ("german", "eins"), ("german", "hund")}, seen


def test_card_names_the_file_only_when_several_are_ticked():
    app, g, e = two_files()
    app["flip_card"]()
    assert card(app)[0].startswith(("Translation (english, ", "Translation (german, ")), card(app)
    choose_files(app, "german")
    assert card(app)[0] in ("Foreign (1)", "Foreign (animals)"), card(app)


def test_ok_saves_only_to_the_word_s_own_file():
    g = book("flash_german", ["bank;banka;1"], all_=["bank;banka;1"])
    e = book("flash_english", ["bank;banka;1"], all_=["bank;banka;1"])     # the same word and level in both
    app = start_app(g, e)
    choose_files(app, "english", "german")
    before = e.tab("words_to_learn").updates
    show(app, "bank", "1", file="german")
    app["remove_word"]()
    assert marks(g.tab("words_to_learn")) == {("bank", "1"): ("yes", "")}, marks(g.tab("words_to_learn"))
    assert e.tab("words_to_learn").updates == before
    learned = sorted(zip(app["df_learn"]["file"], app["df_learn"][F2T]))
    assert learned == [("english", ""), ("german", "yes")], learned


def test_wrong_in_all_words_puts_the_word_back_into_its_own_file():
    g = book("flash_german", [], all_=["bank;banka;1"])
    e = book("flash_english", [], all_=["bank;banka;1"])
    app = start_app(g, e)
    choose_files(app, "english", "german")
    set_scope(app, "All Words")
    on_card(app, "bank", "banka", "1", file="english")
    app["wrong_answer"]()
    assert e.tab("words_to_learn").words() == ["bank;banka;1"], e.tab("words_to_learn").words()
    assert g.tab("words_to_learn").words() == [], g.tab("words_to_learn").words()


def test_several_levels_go_on_until_all_have_run_out():
    app = start_app(book("flash_german", ["eins;one;1", "zwei;two;2", "drei;three;3"]))
    choose_groups(app, "1", "2")
    assert app["level_list"].text.get() == "1, 2"
    first = app["chosen_level"]
    assert first in ("1", "2"), first
    other = "2" if first == "1" else "1"
    app["remove_word"]()                       # this level has run out: the other goes on, no message
    assert not [m for kind, m in dialogs if kind == "info"], dialogs
    assert app["chosen_level"] == other and chosen_groups(app) == [other], (app["chosen_level"], chosen_groups(app))
    app["remove_word"]()                       # now both have run out
    infos = [m for kind, m in dialogs if kind == "info"]
    assert infos and f"No words left to learn in '{other}'" in infos[-1], dialogs
    assert chosen_groups(app) == ["(all)"]
    assert card(app)[1] == "drei", card(app)


def test_unticking_a_file_drops_its_words():
    app, g, e = two_files()
    before = (e.tab("words_to_learn").updates, e.tab("words_to_learn_all").updates)
    choose_files(app, "german")
    assert list(app["books"]) == ["german"]
    assert sorted(app["df_learn"]["foreign"]) == ["eins", "hund"]
    assert (e.tab("words_to_learn").updates, e.tab("words_to_learn_all").updates) == before


def test_all_box_loads_every_file():
    app = start_app(book("flash_german", GERMAN), book("flash_english", ENGLISH))
    choose_files(app, "(all)")
    assert sorted(app["books"]) == ["english", "german"]
    assert app["file_list"].get() == ["(all)"] and app["file_list"].text.get() == "(all)"


def test_empty_files_in_all_words_scope():
    app = start_app(book("flash_german", [], all_=[]), book("flash_english", [], all_=[]))
    choose_files(app, "(all)")
    set_scope(app, "All Words")
    assert card(app) == ("No words in these files yet", "Add some!"), card(app)


def test_file_that_cannot_be_loaded_is_named_and_tried_again():
    g = book("flash_german", GERMAN)
    e = book("flash_english")
    e.sheets.append(FakeSheet("words_to_learn", [["word", "translation", "level"], ["cat", "macka", "animals"]]))
    app = start_app(g, e)                      # english first: it cannot be loaded
    assert errors() and "Could not load 'flash_english'" in errors()[0], errors()
    choose_files(app, "english", "german")
    assert list(app["books"]) == ["german"]    # german works, english still does not
    assert "Could not load 'flash_english'" in errors()[-1] and "flash_german" not in errors()[-1], errors()
    e.tab("words_to_learn").grid[0] = ["foreign", "translation", "level"]   # fixed in the browser
    app["file_list"].choose(app["file_list"].get())                       # the list closed again, unchanged
    assert sorted(app["books"]) == ["english", "german"], list(app["books"])


def saved_settings(app):
    with open(app["SETTINGS_FILE"], encoding="utf-8") as fh:
        return json.load(fh)


def test_ticked_files_are_remembered():
    app = start_app(book("flash_german", GERMAN), book("flash_english", ENGLISH))
    assert not os.path.exists(app["SETTINGS_FILE"])                       # starting writes nothing
    choose_files(app, "german", "english")
    assert saved_settings(app) == {"source_files": ["english", "german"], "levels": ["(all)"],
                                   "scope": "Words to learn", "direction": F2T}, saved_settings(app)


def test_start_ticks_the_files_ticked_last_time():
    def files():
        return book("flash_german", GERMAN), book("flash_english", ENGLISH), book("flash_french", ["un;one;1"])
    app = start_app(*files(), settings={"source_files": ["german", "french"]})
    assert app["file_list"].get() == ["french", "german"] and sorted(app["books"]) == ["french", "german"]
    app = start_app(*files(), settings={"source_files": ["(all)"]})
    assert app["file_list"].get() == ["(all)"] and len(app["books"]) == 3
    for settings in ({"source_files": ["spanish"]}, "not json {", {"source_files": "german"}, ["german"]):
        app = start_app(*files(), settings=settings)  # gone, damaged or odd: the first file, as if new
        assert app["file_list"].get() == ["english"], (settings, app["file_list"].get())
        assert not errors(), errors()


def test_ticked_levels_are_remembered():
    app = start_app(book("flash_german", GROUPS))
    choose_groups(app, "animals", "10")
    assert saved_settings(app)["levels"] == ["10", "animals"], saved_settings(app)


def test_start_ticks_the_levels_ticked_last_time():
    app = start_app(book("flash_german", GROUPS), settings={"source_files": ["german"], "levels": ["animals", "10"]})
    assert chosen_groups(app) == ["10", "animals"], chosen_groups(app)
    assert card(app)[0] in ("Foreign (10)", "Foreign (animals)"), card(app)
    for levels, expected in ((["animals", "Unit 9"], ["animals"]),   # a level that is gone drops out
                             (["Unit 9"], ["(all)"]),                # none left: (all)
                             ("animals", ["(all)"]),                 # not a list: as if new
                             ([10, "animals"], ["animals"])):        # not a name: left out
        app = start_app(book("flash_german", GROUPS), settings={"source_files": ["german"], "levels": levels})
        assert chosen_groups(app) == expected, (levels, chosen_groups(app))
        assert not errors(), errors()
    app = start_app(book("flash_german", GROUPS), settings={"source_files": ["german"]})   # saved before levels were
    assert chosen_groups(app) == ["(all)"] and not errors(), errors()


def test_levels_the_app_changes_itself_are_not_saved():
    app = start_app(book("flash_german", ["eins;one;1", "zwei;two;2"]))
    choose_groups(app, "1")
    app["remove_word"]()                       # level 1 has run out: the app goes on with (all)
    assert chosen_groups(app) == ["(all)"]
    assert saved_settings(app)["levels"] == ["1"]
    set_direction(app, T2F)                    # another choice of yours keeps the levels you ticked
    assert saved_settings(app)["levels"] == ["1"] and saved_settings(app)["direction"] == T2F
    # A file that cannot be loaded at the start (say, offline) does not forget the levels either.
    e = book("flash_english")
    e.sheets.append(FakeSheet("words_to_learn", [["word", "translation", "level"], ["cat", "macka", "animals"]]))
    app = start_app(e, settings={"source_files": ["english"], "levels": ["animals"]})
    assert errors() and chosen_groups(app) == ["(all)"]
    assert saved_settings(app) == {"source_files": ["english"], "levels": ["animals"]}   # starting writes nothing


def test_scope_and_direction_are_remembered():
    app = start_app(book("flash_german", ["eins;one;1"], all_=["eins;one;1", "zwei;two;2"]))
    set_scope(app, "All Words")
    set_direction(app, T2F)
    assert (saved_settings(app)["scope"], saved_settings(app)["direction"]) == ("All Words", T2F), saved_settings(app)
    app = start_app(book("flash_german", ["eins;one;1"], all_=["eins;one;1", "zwei;two;2"]),
                    settings=saved_settings(app))
    assert (app["selected_scope"].get(), app["selected_direction"].get()) == ("All Words", T2F)
    assert app["scope_button"].cget("text") == "All Words" and app["direction_button"].cget("text") == T2F
    assert card(app) in (("Translation (1)", "one"), ("Translation (2)", "two")), card(app)
    for odd in ({"scope": "Everything", "direction": ["x"]}, {"scope": None}):   # unknown: as if new
        app = start_app(book("flash_german", ["eins;one;1"]), settings=odd)
        assert (app["selected_scope"].get(), app["selected_direction"].get()) == ("Words to learn", F2T)
        assert card(app) == ("Foreign (1)", "eins") and not errors(), (card(app), errors())


def test_remembered_levels_are_checked_in_the_remembered_direction():
    def german():                              # level 1 is learned Translation -> Foreign only
        return FakeBook("flash_german", [learn_tab(["eins;one;1;;yes", "zwei;two;2;;"])])
    app = start_app(german(), settings={"source_files": ["german"], "levels": ["1"], "direction": T2F})
    assert chosen_groups(app) == ["(all)"] and card(app) == ("Translation (2)", "two"), card(app)
    app = start_app(german(), settings={"source_files": ["german"], "levels": ["1"], "direction": F2T})
    assert chosen_groups(app) == ["1"] and card(app) == ("Foreign (1)", "eins"), card(app)


def test_level_without_words_left_at_start_is_not_ticked():
    learned = learn_tab(["eins;one;1;yes;", "zwei;two;2;;"])     # level 1 is learned this way
    app = start_app(FakeBook("flash_german", [learned]), settings={"source_files": ["german"], "levels": ["1"]})
    assert chosen_groups(app) == ["(all)"] and card(app) == ("Foreign (2)", "zwei"), card(app)


def tick_boxes(tick_list):
    """The tick boxes of an open list, by their text."""
    box = tick_list.panel.winfo_children()[0]
    return {w.cget("text"): w for w in box.winfo_children() if w.winfo_class() == "Checkbutton"}


def test_tick_list_stays_open_and_applies_on_ok():
    app = start_app(book("flash_german", GROUPS))
    levels = app["level_list"]
    levels.open()
    boxes = tick_boxes(levels)
    assert list(boxes) == ["(all)", "1", "2", "10", "animals", "Colors"], list(boxes)
    assert all(tick.get() for tick in levels.ticks.values())   # (all) chosen: every box ticked
    boxes["(all)"].invoke()                                    # (all) off: every box off
    assert not any(tick.get() for tick in levels.ticks.values())
    boxes["animals"].invoke()
    boxes["Colors"].invoke()
    assert levels.panel is not None and chosen_groups(app) == ["(all)"]   # open, nothing used yet
    levels.close()                                             # OK
    assert levels.panel is None
    assert chosen_groups(app) == ["animals", "Colors"] and levels.text.get() == "animals, Colors"
    assert card(app)[0] in ("Foreign (animals)", "Foreign (Colors)"), card(app)
    choose_groups(app, "1", "2", "10", "animals")
    assert levels.text.get() == "4 levels", levels.text.get()  # the names would not fit


def test_tick_list_all_box_escape_and_click_outside():
    app = start_app(book("flash_german", GROUPS))
    levels = app["level_list"]
    levels.open()
    tick_boxes(levels)["10"].invoke()          # one box off: (all) goes off, the others stay ticked
    assert not levels.ticks["(all)"].get() and levels.ticks["1"].get() and not levels.ticks["10"].get()
    assert levels.panel.bind("<Escape>")       # Escape closes the list without a change
    levels.close(apply=False)
    assert levels.panel is None and chosen_groups(app) == ["(all)"]
    levels.open()
    boxes = tick_boxes(levels)
    boxes["(all)"].invoke()
    boxes["2"].invoke()
    levels.click(types.SimpleNamespace(x_root=-5000, y_root=-5000))      # a click outside the list
    assert levels.panel is None and chosen_groups(app) == ["2"] and levels.text.get() == "2"
    levels.open()
    for box in tick_boxes(levels).values():   # everything off is the same as (all)
        if box.cget("text") != "(all)" and levels.ticks[box.cget("text")].get():
            box.invoke()
    levels.close()
    assert chosen_groups(app) == ["(all)"], chosen_groups(app)


# ------------------------------------ All Words: each word once per round ---

def infos():
    return [m for kind, m in dialogs if kind == "info"]


def next_cards(app, how_many, answer="remove_word"):
    """Answer the card on show and the ones after it; the words of the next how_many cards."""
    words = []
    for _ in range(how_many):
        app[answer]()
        words.append(card(app)[1])
    return words


def test_all_words_shows_each_word_once_then_starts_over():
    app = start_app(book("flash_german", GROUPS, all_=GROUPS))
    set_scope(app, "All Words")
    first_round = [card(app)[1]] + next_cards(app, 6)
    assert sorted(first_round) == sorted(w.split(";")[0] for w in GROUPS), first_round   # every word once
    assert not infos(), infos()
    second_round = next_cards(app, 7, answer="wrong_answer")   # X as well as OK
    assert infos() and "gone through all 7 words" in infos()[0], infos()
    assert second_round[0] != first_round[-1], (first_round, second_round)   # not the same card twice in a row
    assert sorted(second_round) == sorted(first_round), second_round
    assert len(infos()) == 1, infos()


def test_all_words_round_of_the_ticked_levels():
    app = start_app(book("flash_german", GROUPS, all_=GROUPS))
    choose_groups(app, "animals")
    set_scope(app, "All Words")
    cards = [card(app)[1]] + next_cards(app, 2)
    assert sorted(cards[:2]) == ["cat", "dog"] and cards[2] == cards[0], cards
    assert infos() and "gone through all 2 words" in infos()[0], infos()


def test_all_words_round_is_per_direction():
    app = start_app(book("flash_german", GROUPS, all_=GROUPS))
    set_scope(app, "All Words")
    next_cards(app, 6)                         # every word Foreign -> Translation
    set_direction(app, T2F)                    # the other way round, they are all new
    cards = [card(app)[1]] + next_cards(app, 6)
    assert len(set(cards)) == 7 and not infos(), (cards, infos())


def test_all_words_with_one_word_repeats_it_without_a_message():
    app = start_app(book("flash_german", ["eins;one;1"], all_=["eins;one;1"]))
    set_scope(app, "All Words")
    assert next_cards(app, 3) == ["eins"] * 3 and not infos(), infos()


def test_words_to_learn_still_picks_at_random():
    app = start_app(book("flash_german", ["eins;one;1", "zwei;two;1"], all_=["eins;one;1", "zwei;two;1"]))
    next_cards(app, 10, answer="wrong_answer")  # X: the word stays on the list
    assert not infos(), infos()                 # no rounds in Words to learn


# ----------------------------------------------- the counter between X and OK ---

def count(app):
    return app["count_label"].cget("text")


def test_counter_shows_the_words_left_in_the_ticked_levels():
    app = start_app(book("flash_german", GROUPS, all_=GROUPS))
    assert count(app) == "7 out of 7 words left", count(app)
    choose_groups(app, "animals", "2")
    assert count(app) == "4 out of 4 words left", count(app)
    show(app, "cat", "animals")
    app.ns["remove_word"]()                    # green OK: one less at once, before the save is done
    assert count(app) == "3 out of 4 words left", count(app)
    app["wait_for_saves"]()
    assert count(app) == "3 out of 4 words left", count(app)
    set_direction(app, T2F)                    # the other way, cat is still to learn
    assert count(app) == "4 out of 4 words left", count(app)
    show(app, "cat", "animals")
    app["remove_word"]()                       # now learned both ways: it leaves words_to_learn ...
    assert "cat" not in set(app["df_learn"]["foreign"])
    assert count(app) == "3 out of 4 words left", count(app)   # ... but still counts in the total
    choose_groups(app, "10")
    assert count(app) == "1 out of 1 word left", count(app)


def test_counter_total_takes_in_the_words_only_in_all_words():
    app = start_app(book("flash_german", ["eins;one;1"], all_=GROUPS))   # 6 words learned both ways
    assert count(app) == "1 out of 7 words left", count(app)
    choose_groups(app, "1")
    assert count(app) == "1 out of 1 word left", count(app)


def test_counter_in_all_words_counts_the_words_not_drawn_yet():
    app = start_app(book("flash_german", ["eins;one;1"], all_=GROUPS))
    set_scope(app, "All Words")
    assert count(app) == "6 out of 7 words left", count(app)   # the card on show is drawn
    app["remove_word"]()                       # OK: the next card
    assert count(app) == "5 out of 7 words left", count(app)
    on_card(app, "red", "cervena", "Colors")
    app["wrong_answer"]()                      # X as well
    assert count(app) == "4 out of 7 words left", count(app)
    set_direction(app, T2F)                    # the other way round, only the card on show is drawn
    assert count(app) == "6 out of 7 words left", count(app)
    choose_groups(app, "Colors")
    assert count(app) == "0 out of 1 word left", count(app)
    set_scope(app, "Words to learn")           # the X put red back Foreign -> Translation only, so
    assert chosen_groups(app) == ["(all)"]     # Colors has nothing to learn this way: all levels
    assert count(app) == "1 out of 7 words left", count(app)   # eins, of all 7 words


def test_counter_in_all_words_starts_again_with_a_new_round():
    app = start_app(book("flash_german", GROUPS, all_=GROUPS))
    set_scope(app, "All Words")
    next_cards(app, 6)
    assert count(app) == "0 out of 7 words left", count(app)   # the last card of the round
    next_cards(app, 1)
    assert infos() and count(app) == "6 out of 7 words left", (infos(), count(app))


def test_counter_adds_up_the_ticked_files():
    app, g, e = two_files()
    assert count(app) == "4 out of 4 words left", count(app)
    choose_groups(app, "animals")              # hund and cat, one from each file
    assert count(app) == "2 out of 2 words left", count(app)
    choose_files(app, "german")
    assert count(app) == "1 out of 1 word left", count(app)


def test_counter_reaches_zero_and_counts_a_failed_save_back():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1"])
    app = start_app(g)
    assert count(app) == "1 out of 1 word left", count(app)
    g.tab("words_to_learn").fail = True
    app["remove_word"]()                       # the save fails: the word is back
    assert count(app) == "1 out of 1 word left", count(app)
    g.tab("words_to_learn").fail = False
    app["remove_word"]()
    assert count(app) == "0 out of 1 word left", count(app)
    assert card(app)[0] == "No words left to learn", card(app)


def test_counter_total_takes_in_a_word_added_by_hand():
    g = book("flash_german", ["eins;one;1"], all_=["eins;one;1"])
    app = start_app(g)
    edited_by_hand(g.tab("words_to_learn"), ["eins;one;1;;", "drei;three;1;;"])
    show(app, "eins", "1")
    app["remove_word"]()                       # the save brings in drei, not in words_to_learn_all yet
    assert g.tab("words_to_learn_all").words() == ["eins;one;1"]
    assert count(app) == "1 out of 2 words left", count(app)


def test_counter_is_empty_while_the_words_load():
    g = book("flash_german", ["eins;one;1"])
    slow_reads(g)
    with watching_the_window() as seen:
        app = start_app(g)
    while_loading = [texts for shown, busy, texts in seen if "Loading your words..." in texts]
    assert while_loading and not any(t.endswith(("word", "words", "left")) for texts in while_loading
                                     for t in texts), while_loading
    assert count(app) == "1 out of 1 word left", count(app)


def run_all():
    tests = [(name, fn) for name, fn in globals().items() if name.startswith("test_") and callable(fn)]
    passed = sum(check(name, fn) for name, fn in tests)
    print(f"\n{passed} of {len(tests)} tests passed")
    return passed == len(tests)


if __name__ == "__main__":
    sys.exit(0 if run_all() else 1)
