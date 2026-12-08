BACKGROUND_COLOR = "#B1DDC6"

import os
import re
import sys
import traceback
from tkinter import *
from tkinter import font as tkfont
from tkinter import messagebox

import random

import gspread
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, "service_account.json")  # Google key of the app's service account
FILE_PREFIX = "flash_"            # every Google Sheet named flash_<language> is one source file
LEARN_SHEET = "words_to_learn"    # tab with the words still to learn
ALL_SHEET = "words_to_learn_all"  # tab with every word ever added (filled automatically)
SCOPES = {"Words to learn": LEARN_SHEET, "All Words": ALL_SHEET}  # Scope dropdown -> tab
ALL_GROUPS = "(all)"              # Level/Group choice that mixes every level and group
COLUMNS = ["foreign", "translation", "level"]
KEY_COLS = ["foreign", "level"]  # a word is identified by its spelling *and* its level/group
DIRECTIONS = ["Foreign -> Translation", "Translation -> Foreign"]  # which side the card shows first
# words_to_learn has one more column per direction, named like the direction:
# 'yes' once the word is learned that way, empty while it is still to learn.
LEARNED = "yes"
LEARN_COLUMNS = COLUMNS + DIRECTIONS
TIMER_STOPPED = "Stopped (click to flip Cards)"
TIMER_OPTIONS = [TIMER_STOPPED] + [str(seconds) for seconds in range(1, 16)]  # Time in Seconds dropdown
COUNTDOWN_COLOR = "#3A7D63"
TITLE_FONT = ("Ariel",22,"italic")
WORD_FONT = ("Ariel",30,"bold")
NOTE_FONT = ("Ariel",24,"bold")   # the part of a word in brackets: a bit smaller than the word
COUNTDOWN_FONT = ("Ariel",22,"bold")
IMAGE_SCALE = (3, 4)  # show the card and button pictures at 3/4 of their size, so the window fits a laptop screen

# ---------------------------- UI SETUP ------------------------------- #
window = Tk()
window.title("Flashcards")

def report_error(error_type, error, error_traceback):
    """
    An unexpected error in a button, dropdown or timer: show it in a message box,
    so it is not lost when the app runs without a command-line window (Flashcards.pyw).
    """
    if sys.stderr:
        traceback.print_exception(error_type, error, error_traceback)
    messagebox.showerror("Flashcards", f"Something unexpected went wrong:\n{error_type.__name__}: {error}\n\n"
                                   "The app keeps running. If it happens again, restart it.")

window.report_callback_exception = report_error
window.config(padx=25, pady=20,bg=BACKGROUND_COLOR)
controls = Frame(window, bg=BACKGROUND_COLOR)       # Source File, Scope, Level/Group
controls.grid(row=0, column=0, columnspan=2)
card_controls = Frame(window, bg=BACKGROUND_COLOR)  # Direction, Time in Seconds
card_controls.grid(row=1, column=0, columnspan=2, pady=(5, 10))
def load_image(name):
    """A picture from the images folder, shrunk by IMAGE_SCALE."""
    zoom, shrink = IMAGE_SCALE
    return PhotoImage(file=os.path.join(BASE_DIR, "images", name)).zoom(zoom).subsample(shrink)

front_img = load_image("card_front.png")
back_img = load_image("card_back.png")
CARD_WIDTH, CARD_HEIGHT = front_img.width(), front_img.height()
TEXT_WIDTH = CARD_WIDTH - 80  # longer text wraps onto the next line
canvas = Canvas(height=CARD_HEIGHT, width=CARD_WIDTH)
canvas_image = canvas.create_image(CARD_WIDTH // 2, CARD_HEIGHT // 2, image=front_img)
# title, word and bracket text are stacked from the top down by stack_card_text()
title = canvas.create_text(CARD_WIDTH // 2, 0, text="", font=TITLE_FONT, width=TEXT_WIDTH, justify="center", anchor="n")
word = canvas.create_text(CARD_WIDTH // 2, 0, text="", font=WORD_FONT, width=TEXT_WIDTH, justify="center", anchor="n")
note = canvas.create_text(CARD_WIDTH // 2, 0, text="", font=NOTE_FONT, width=TEXT_WIDTH, justify="center", anchor="n")
countdown = canvas.create_text(CARD_WIDTH // 2, int(CARD_HEIGHT * 0.14), text="", font=COUNTDOWN_FONT,
                               fill=COUNTDOWN_COLOR)
BLANK_ROW = tkfont.Font(font=TITLE_FONT).metrics("linespace")  # the empty row between title, word and bracket text
TEXT_TOP = int(CARD_HEIGHT * 0.14) + tkfont.Font(font=COUNTDOWN_FONT).metrics("linespace")  # stay below the countdown
canvas.config(bg=BACKGROUND_COLOR, highlightthickness=0)
canvas.grid(row=2, column=0,columnspan = 2)
canvas.bind("<Button-1>", lambda event: turn_card())  # a click on the card turns it over

def add_control(frame, column, label, variable, options, command, width=16):
    """A label with a dropdown below it, in one of the rows above the card."""
    Label(frame, text=label, font=("Ariel",10), bg=BACKGROUND_COLOR).grid(row=0, column=column, sticky="w", padx=10)
    dropdown = OptionMenu(frame, variable, *options, command=command)
    dropdown.config(font=("Ariel",12,"bold"), width=width)
    dropdown.grid(row=1, column=column, padx=10)
    return dropdown

def add_toggle(frame, column, label, variable, options, command, width=16):
    """
    A label with a button below it that shows the chosen one of two options;
    each click switches to the other option and updates the app like a dropdown would.
    """
    options = list(options)

    def switch():
        variable.set(options[1 - options.index(variable.get())])
        command(variable.get())

    Label(frame, text=label, font=("Ariel",10), bg=BACKGROUND_COLOR).grid(row=0, column=column, sticky="w", padx=10)
    button = Button(frame, textvariable=variable, command=switch, font=("Ariel",12,"bold"), width=width,
                    cursor="hand2")
    button.grid(row=1, column=column, padx=10)
    return button

foreign = ""
translation = ""
chosen_level = ""
card_side = None      # "front", "back", or None while no word is on the card
countdown_job = None  # the pending one-second step of the countdown

def card_sides():
    """(title, text) of the side shown first and of the side shown second."""
    foreign_side = (f"Foreign ({chosen_level})", foreign)
    translation_side = (f"Translation ({chosen_level})", translation)
    if direction() == DIRECTIONS[0]:
        return foreign_side, translation_side
    return translation_side, foreign_side

def split_brackets(text):
    """
    'economy (The economy is the world of money)' -> ('economy', '(The economy is the world of money)').
    Only a bracket after a space starts a new line, and several of them each get a line
    of their own. A bracket right after a letter, as in 'Lass(t) los!', stays where it is.
    """
    text = text.strip()
    match = re.search(r"\s\(", text)
    if not match:
        return text, ""
    return text[:match.start()].strip(), re.sub(r"\s+\(", "\n(", text[match.start():].strip())

def set_card_text(title_text, word_text, color):
    """Write title, word and its bracket text on the card."""
    main_text, note_text = split_brackets(word_text)
    for item, text in ((title, title_text), (word, main_text), (note, note_text)):
        canvas.itemconfig(item, text=text, fill=color)
    stack_card_text()

def stack_card_text():
    """Stack title, word and bracket text in the middle of the card, with a blank row between them."""
    parts = [item for item in (title, word, note) if canvas.itemcget(item, "text")]
    heights = [canvas.bbox(item)[3] - canvas.bbox(item)[1] for item in parts]
    total = sum(heights) + BLANK_ROW * (len(parts) - 1)
    top = max(CARD_HEIGHT // 2 - total // 2, TEXT_TOP)
    for item, height in zip(parts, heights):
        canvas.coords(item, CARD_WIDTH // 2, top)
        top += height + BLANK_ROW

def draw_side(side):
    """Draw one side of the current word: 'front' (white card) or 'back' (green card)."""
    global card_side
    first, second = card_sides()
    title_text, word_text = first if side == "front" else second
    color = "black" if side == "front" else "white"
    canvas.itemconfig(canvas_image, image=front_img if side == "front" else back_img)
    set_card_text(title_text, word_text, color)
    card_side = side

def show_front():
    """Show the first side of the current word and start the countdown, if one is set."""
    draw_side("front")
    start_countdown()

def flip_card():
    """Show the second side of the current word."""
    stop_countdown()
    draw_side("back")

def turn_card():
    """A click on the card: front -> back, back -> front (without a new countdown)."""
    if card_side == "front":
        flip_card()
    elif card_side == "back":
        draw_side("front")

def start_countdown():
    """Count down from the 'Time in Seconds' value and turn the card at zero."""
    stop_countdown()
    if timer() != TIMER_STOPPED and card_side == "front":
        count_down(int(timer()))

def count_down(seconds_left):
    global countdown_job
    if seconds_left <= 0:
        countdown_job = None
        flip_card()
        return
    canvas.itemconfig(countdown, text=str(seconds_left))
    countdown_job = window.after(1000, count_down, seconds_left - 1)

def stop_countdown():
    global countdown_job
    if countdown_job is not None:
        window.after_cancel(countdown_job)
        countdown_job = None
    canvas.itemconfig(countdown, text="")

def change_direction(_direction):
    """
    Show the current word from the other side. In 'Words to learn' each direction
    has its own words still to learn, so the Level/Group list is reloaded, and a
    word already learned in the new direction makes way for another one.
    """
    if SCOPES[scope()] == LEARN_SHEET:
        if card_side is None or (foreign, chosen_level) not in keys_of(current_words()):
            start_cards()
            return
        set_group_options(groups_of(current_words()))
    if card_side is not None:
        show_front()  # the same word again, now from the other side

def change_timer(_seconds):
    if card_side == "front":
        start_countdown()  # restarts with the new time, or stops it
    else:
        stop_countdown()

def show_empty_state():
    """Show a final card instead of crashing when there are no words to show."""
    global card_side
    stop_countdown()
    card_side = None
    if SCOPES[scope()] == ALL_SHEET:
        title_text, word_text = "No words in this file yet", "Add some!"
    else:
        title_text, word_text = "No words left to learn", "Well done!"
        if not words_left(other_direction()).empty:
            word_text += " (More to learn in the other Direction)"
    canvas.itemconfig(canvas_image, image=front_img)
    set_card_text(title_text, word_text, "black")
    right_button.config(state="disabled")
    wrong_button.config(state="disabled")

def get_word():
    global foreign
    global translation
    global nested_dict
    global chosen_level
    rebuild_nested_dict()
    available_levels = sorted(nested_dict.keys(), key=group_order)
    if not available_levels:
        selected_level.set(ALL_GROUPS)
        set_group_options([])
        show_empty_state()
        return

    if level() == ALL_GROUPS:
        chosen_level = random.choice(available_levels)
    elif level() in available_levels:
        chosen_level = level()
    else:
        # The last word of the chosen level/group has just been learned.
        messagebox.showinfo("Flashcards", f"No words left to learn in '{level()}' ({direction()}).\n"
                                      "The app continues with all levels/groups.")
        selected_level.set(ALL_GROUPS)
        chosen_level = random.choice(available_levels)
    set_group_options(available_levels)

    new_word = random.choice(nested_dict[chosen_level])
    foreign = new_word["foreign"]
    translation = new_word["translation"]
    show_front()


# ---------------------------- Levels and groups ------------------------------- #
def normalise_level(text):
    """
    A whole number is kept the way level_cell() saves it: '2.0' and '02' (how a
    number may come out of a sheet) become '2'. Text stays as it is.
    """
    return str(int(text.split(".")[0])) if re.fullmatch(r"-?\d+(\.0+)?", text) else text

def level_cell(level_text):
    """Save whole-number levels as numbers in the sheet, everything else as text."""
    return int(level_text) if re.fullmatch(r"-?\d+", level_text) else level_text

def group_order(group):
    """Sort numbers by value first (2 before 10), then text alphabetically."""
    if re.fullmatch(r"-?\d+(\.\d+)?", group):
        return (0, float(group), "")
    return (1, 0.0, group.lower())

def groups_of(words):
    """The levels/groups that occur in a words table, in dropdown order."""
    return sorted(words["level"].unique(), key=group_order)

def set_group_options(groups):
    """Fill the Level/Group dropdown with '(all)' and the given levels/groups."""
    menu = level_dropdown["menu"]
    menu.delete(0, "end")
    for option in [ALL_GROUPS] + list(groups):
        menu.add_command(label=option, command=lambda value=option: choose_group(value))

def choose_group(group):
    selected_level.set(group)
    get_word()


# ---------------------------- Google Sheets ------------------------------- #
def find_languages(client):
    """Map name -> file id for every Google Sheet named flash_<name>."""
    languages = {}
    for file in client.list_spreadsheet_files():
        if not file["name"].startswith(FILE_PREFIX):
            continue
        name = file["name"][len(FILE_PREFIX):]
        if name in languages:  # two files with the same name: keep both apart
            name = f"{name} ({file['id'][:6]})"
        languages[name] = file["id"]
    return dict(sorted(languages.items()))

def empty_words(columns=COLUMNS):
    return pd.DataFrame({name: pd.Series(dtype="object") for name in columns})

def read_words(sheet, learned=False):
    """
    Read one tab into a words table. A tab that does not exist yet (None) or has
    nothing in it counts as empty. Levels are kept as text, so they can be numbers
    or group names.
    Blank rows and rows without a word or a level are skipped.
    With learned=True (the words_to_learn tab) the table also gets a column per
    direction: 'yes' (in any case) counts as learned, anything else as not yet;
    a missing column counts as nothing learned yet.
    """
    columns = LEARN_COLUMNS if learned else COLUMNS
    rows = sheet.get_all_values() if sheet is not None else []
    if not any(str(cell).strip() for row in rows for cell in row):  # an empty tab reads as [[]]
        return empty_words(columns)
    words = pd.DataFrame(rows[1:], columns=[str(name).strip().lower() for name in rows[0]])
    missing_columns = [name for name in COLUMNS if name not in words.columns]
    if missing_columns:
        raise ValueError(f"The first row of the tab '{sheet.title}' must name the columns "
                         f"{', '.join(COLUMNS)} (missing: {', '.join(missing_columns)}).")
    for way in columns[len(COLUMNS):]:
        words[way] = words[way.lower()] if way.lower() in words.columns else ""
    words = words[columns].astype(str).apply(lambda column: column.str.strip())
    for way in columns[len(COLUMNS):]:
        words[way] = [LEARNED if value.lower() == LEARNED else "" for value in words[way]]
    words["level"] = words["level"].map(normalise_level)
    usable = (words["foreign"] != "") & (words["level"] != "")
    skipped = words[~usable & ((words["foreign"] != "") | (words["translation"] != ""))]
    if not skipped.empty:
        print(f"Skipped {len(skipped)} row(s) in '{sheet.title}' without a word or a level.")
    return words[usable].reset_index(drop=True)

def open_sheet(book, sheet_title):
    """The tab of that name, or None if the file has not got it (any more)."""
    try:
        return book.worksheet(sheet_title)
    except gspread.WorksheetNotFound:
        return None

def write_words(book, sheet_title, words, sheet):
    """
    Replace the contents of one tab with a words table. The caller passes the tab
    it has looked up already, or None when the file has not got it: then it is created.
    words_to_learn gets the learned columns too, words_to_learn_all only the words.
    """
    columns = LEARN_COLUMNS if sheet_title == LEARN_SHEET else COLUMNS
    if sheet is None:
        sheet = book.add_worksheet(title=sheet_title, rows=1000, cols=len(columns))
    values = [list(columns)] + [[foreign_text, translation_text, level_cell(level_text), *learned]
                                for foreign_text, translation_text, level_text, *learned
                                in words[columns].itertuples(index=False, name=None)]
    if len(values) > sheet.row_count:
        sheet.add_rows(len(values) - sheet.row_count)
    if len(columns) > sheet.col_count:
        sheet.add_cols(len(columns) - sheet.col_count)
    # Blank out what is left below the new list in the same call, so the tab is
    # never empty half-way through a save.
    blanks = [[""] * len(columns)] * (sheet.row_count - len(values))
    sheet.update(values + blanks, range_name="A1")

def keys_of(df):
    """The (foreign, level) pairs of a words table, as a set."""
    return set(map(tuple, df[KEY_COLS].to_numpy()))

def with_learned_columns(words):
    """A copy of a words table with an empty learned column for each direction."""
    words = words.copy()
    for way in DIRECTIONS:
        words[way] = ""
    return words

def words_left(way):
    """The words in words_to_learn not yet learned in the direction way."""
    return df_learn[df_learn[way] != LEARNED]

def sync_to_all():
    """
    Add any missing rows (by KEY_COLS) from the 'words_to_learn' tab (df_learn)
    to the 'words_to_learn_all' tab (df_all). Updates both the sheet and memory.
    Returns the number of rows added to df_all.
    """
    global df_all, df_learn

    # Identify rows in df_learn that are not yet in df_all
    known = keys_of(df_all)
    new_rows = pd.Series([key not in known for key in map(tuple, df_learn[KEY_COLS].to_numpy())],
                         dtype=bool, index=df_learn.index)
    missing = df_learn.loc[new_rows, COLUMNS].copy()

    if not missing.empty:
        # Update df_all in memory
        if df_all.empty:
            df_all = missing.reset_index(drop=True)
        else:
            df_all = pd.concat([df_all, missing], ignore_index=True)
        # Deduplicate on the same key
        df_all = df_all.drop_duplicates(subset=KEY_COLS).reset_index(drop=True)
        # Save the result back to the sheet
        write_words(book, ALL_SHEET, df_all, open_sheet(book, ALL_SHEET))
        print(f"Copied {len(missing)} new word(s) from {LEARN_SHEET} to {ALL_SHEET}.")

    return len(missing)

def load_language(language):
    """Open a source file (Google Sheet), fill in missing tabs and show its first card."""
    global book, df_all, df_learn
    try:
        book = client.open_by_key(languages[language])
        tabs = {sheet.title: sheet for sheet in book.worksheets()}
        df_all = read_words(tabs.get(ALL_SHEET))
        df_learn = read_words(tabs.get(LEARN_SHEET), learned=True)

        # Neither tab has to exist yet: in a new file you only fill in
        # 'words_to_learn', and 'words_to_learn_all' is filled from it below.
        if LEARN_SHEET not in tabs:
            df_learn = with_learned_columns(df_all)
            write_words(book, LEARN_SHEET, df_learn, None)
        if ALL_SHEET not in tabs:
            write_words(book, ALL_SHEET, df_all, None)
        sync_to_all()
    except Exception as error:
        df_all, df_learn = empty_words(), empty_words(LEARN_COLUMNS)
        messagebox.showerror("Flashcards", f"Could not load '{FILE_PREFIX}{language}':\n{error}")

    start_cards()

def change_scope(_scope):
    start_cards()

def start_cards():
    """After the source file or scope changed: reload the Level/Group list and show a card."""
    if level() not in groups_of(current_words()):
        selected_level.set(ALL_GROUPS)
    right_button.config(state="normal")
    wrong_button.config(state="normal")
    get_word()

def current_words():
    """
    The words the cards come from: the tab chosen in the Scope dropdown. In
    'Words to learn' only the words not yet learned in the chosen direction.
    """
    return df_all if SCOPES[scope()] == ALL_SHEET else words_left(direction())

def this_word(words=None):
    """Which rows of a words_to_learn table hold the word on the card (this word at this
    level only: the same word may be listed at another level with another meaning).
    Without a table it looks in df_learn, the list the cards come from."""
    if words is None:
        words = df_learn
    return (words["foreign"] == foreign) & (words["level"] == chosen_level)

def save_learn(change, problem):
    """
    Save a change to the 'words_to_learn' tab, starting from what the tab holds now,
    so words and marks you edited there by hand are kept. change() gets the table as
    read back and returns the table to save, or None when there is nothing to save.
    df_learn becomes what the sheet holds afterwards. A save is one look-up, one read
    and one write, which takes a little longer than writing alone.
    Shows 'problem' and changes nothing if the tab could not be read or written;
    returns False only then.
    OK and X are off while the app waits for the sheet, so a click that comes in
    meanwhile, such as the second half of a double-click, does not answer the next card.
    """
    global df_learn
    set_answer_buttons("disabled")
    try:
        sheet = open_sheet(book, LEARN_SHEET)  # deleted by hand: counts as an empty tab
        fresh = read_words(sheet, learned=True)
        updated = change(fresh)
        if updated is not None:
            write_words(book, LEARN_SHEET, updated, sheet)
    except Exception as error:
        messagebox.showerror("Flashcards", f"{problem}\n{error}")
        return False
    finally:
        # Tk handles the clicks that came in meanwhile before it runs idle tasks,
        # so those clicks still find the buttons off.
        window.after_idle(release_answer_buttons)
    df_learn = fresh if updated is None else updated
    return True

def set_answer_buttons(state):
    """Switch the green OK and the red X on ('normal') or off ('disabled')."""
    right_button.config(state=state)
    wrong_button.config(state=state)

def release_answer_buttons():
    """OK and X on again after a save, unless the card says there is no word left to answer."""
    if card_side is not None:
        set_answer_buttons("normal")

def remove_word():
    """
    Green OK: in 'Words to learn' the word is learned in the chosen direction,
    which is saved as 'yes' in its column. Learned both ways, it leaves the list.
    """
    if SCOPES[scope()] == ALL_SHEET:
        # Reviewing 'All Words' never deletes anything: that tab keeps every word.
        get_word()
        return

    def learn(words):
        rows = this_word(words)
        if not rows.any():
            return None  # the word is no longer in the tab: don't put it back there
        words = words.copy()
        words.loc[rows, direction()] = LEARNED
        learned_both_ways = (words[DIRECTIONS] == LEARNED).all(axis=1)
        return words[~learned_both_ways].reset_index(drop=True)

    if not save_learn(learn, "Your progress could not be saved to Google Sheets, "
                             "so the word stays in the list:"):
        return
    get_word()

def wrong_answer():
    """Red X: show the next card. In 'All Words', also put the word back on the learning list
    for the chosen direction."""
    if SCOPES[scope()] == ALL_SHEET and not relearn_word():
        return
    get_word()

def relearn_word():
    """
    Put the word on the card back on the 'words_to_learn' tab for the chosen
    direction: clear its 'yes' there, or add the word again if it has left the
    list (then it was learned both ways, so the other direction stays learned).
    A word that is to learn this way already needs no save: nothing is written.
    Returns False if it could not be saved.
    """
    rows = this_word()
    if rows.any() and not (df_learn.loc[rows, direction()] == LEARNED).any():
        return True  # still to learn this way: nothing to read and nothing to save

    def put_back(words):
        rows = this_word(words)
        if rows.any():
            if not (words.loc[rows, direction()] == LEARNED).any():
                return None  # it is to learn this way in the tab already
            words = words.copy()
            words.loc[rows, direction()] = ""
            return words
        word_row = pd.DataFrame([{"foreign": foreign, "translation": translation, "level": chosen_level,
                                  direction(): "", other_direction(): LEARNED}])[LEARN_COLUMNS]
        return word_row if words.empty else pd.concat([words, word_row], ignore_index=True)

    return save_learn(put_back, "The word could not be put back on your learning list:")

def rebuild_nested_dict():
    global nested_dict
    nested_dict = {}

    for level_name, words in current_words().groupby('level'):
        nested_dict[level_name] = words.drop(columns='level').to_dict(orient='records')


##Buttons
right_image = load_image("right.png")
right_button = Button(image=right_image, highlightthickness=0,command=remove_word)
right_button.grid(row=3, column=1)

wrong_image = load_image("wrong.png")
wrong_button = Button(image=wrong_image, highlightthickness=0,command=wrong_answer)
wrong_button.grid(row=3, column=0)

nested_dict = {}
df_all, df_learn = empty_words(), empty_words(LEARN_COLUMNS)

def level():
    return selected_level.get()

def scope():
    return selected_scope.get()

def direction():
    return selected_direction.get()

def other_direction():
    return DIRECTIONS[1 - DIRECTIONS.index(direction())]

def timer():
    return selected_timer.get()

def work_area():
    """(left, top, right, bottom) of the screen without the Windows taskbar; the whole screen elsewhere."""
    try:
        import ctypes
        from ctypes import wintypes
        area = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0):  # SPI_GETWORKAREA
            return area.left, area.top, area.right, area.bottom
    except (AttributeError, ImportError, OSError):
        pass
    return 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()

def center_window():
    """Put the window in the middle of the screen, above the taskbar."""
    window.update_idletasks()  # let Tk work out the window's size first
    left, top, right, bottom = work_area()
    x = left + max((right - left - window.winfo_reqwidth()) // 2, 0)
    y = top + max((bottom - top - window.winfo_reqheight()) // 2, 0)
    window.geometry(f"+{x}+{y}")

def give_up(message):
    """Show a start-up problem and close the app."""
    window.withdraw()
    messagebox.showerror("Flashcards", message)
    window.destroy()
    raise SystemExit(1)

# ---------------------------- Start ------------------------------- #
if not os.path.exists(KEY_FILE):
    give_up(f"The Google key file is missing:\n{KEY_FILE}\n\n"
            "See 'Google Sheets setup' in the README.")
try:
    client = gspread.service_account(filename=KEY_FILE)
    languages = find_languages(client)
except Exception as error:
    give_up(f"Could not connect to Google Sheets:\n{error}")
if not languages:
    give_up(f"No Google Sheet named '{FILE_PREFIX}<name>' is shared with the app yet.\n\n"
            "See 'Google Sheets setup' in the README.")

selected_language = StringVar(value=next(iter(languages)))
selected_scope = StringVar(value=next(iter(SCOPES)))
selected_level = StringVar(value=ALL_GROUPS)
selected_direction = StringVar(value=DIRECTIONS[0])
selected_timer = StringVar(value=TIMER_STOPPED)
language_dropdown = add_control(controls, 0, "Source File:", selected_language, languages, load_language)
scope_button = add_toggle(controls, 1, "Scope:", selected_scope, SCOPES, change_scope)
level_dropdown = add_control(controls, 2, "Level/Group:", selected_level, [ALL_GROUPS], choose_group)
direction_button = add_toggle(card_controls, 0, "Direction:", selected_direction, DIRECTIONS, change_direction, width=22)
timer_dropdown = add_control(card_controls, 1, "Time in Seconds:", selected_timer, TIMER_OPTIONS, change_timer, width=24)

load_language(selected_language.get())
center_window()

window.mainloop()
