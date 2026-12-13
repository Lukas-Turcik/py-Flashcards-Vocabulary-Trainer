BACKGROUND_COLOR = "#B1DDC6"

import json
import os
import queue
import re
import sys
import threading
import time
import traceback
from concurrent import futures
from tkinter import *
from tkinter import font as tkfont
from tkinter import messagebox

import random

# gspread and pandas are imported further down, once the window shows (see Start):
# together they take about two seconds to import.

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, "service_account.json")  # Google key of the app's service account
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")    # your choices of files, levels, scope and direction
FILE_PREFIX = "flash_"            # every Google Sheet named flash_<language> is one source file
LEARN_SHEET = "words_to_learn"    # tab with the words still to learn
ALL_SHEET = "words_to_learn_all"  # tab with every word ever added (filled automatically)
SCOPES = {"Words to learn": LEARN_SHEET, "All Words": ALL_SHEET}  # Scope button -> tab
# What read_file() fetches of a file in one call: every tab with its size and the text of its cells
GRID = {"includeGridData": "true", "fields": "sheets(properties,data(rowData(values(formattedValue))))"}
ALL = "(all)"                     # the tick box for every source file, or every level and group
FILE_COLUMN = "file"              # which source file a word comes from, when the words of several are mixed
DOUBLE_CLICK_PAUSE = 0.5          # seconds after a click on OK or X in which they ignore the next click
SAVE_CHECK_MS = 100               # how often the window looks whether a background save has finished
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
COUNT_FONT = ("Ariel",12,"bold")  # the number of words between X and OK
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

class TickList:
    """
    A dropdown for several choices: it shows what is ticked and opens a list with a
    tick box per option and '(all)' on top. The list stays open while you tick, and
    what you ticked counts once you close it with OK or a click outside it; Escape
    closes it without a change. Nothing ticked counts as '(all)', which also takes
    in options that turn up later.
    """
    ROWS = 15  # a longer list goes on in another column

    def __init__(self, frame, column, label, command, noun, width=16):
        self.options = []       # what can be ticked, without '(all)'
        self.chosen = [ALL]     # [ALL] or the ticked options, in list order
        self.command = command  # called when the list is closed, with True if the choice changed
        self.noun = noun        # 'files' or 'levels': shown with a count when the names don't fit
        self.width = width
        self.panel = None       # the open list
        self.ticks = {}         # option -> the BooleanVar of its tick box, while the list is open
        self.text = StringVar()
        Label(frame, text=label, font=("Ariel",10), bg=BACKGROUND_COLOR).grid(row=0, column=column, sticky="w", padx=10)
        self.button = Menubutton(frame, textvariable=self.text, indicatoron=True, relief=RAISED, borderwidth=2,
                                 highlightthickness=2, anchor="c", font=("Ariel",12,"bold"), width=width,
                                 cursor="hand2")
        self.button.grid(row=1, column=column, padx=10)
        self.button.bind("<Button-1>", self.open)
        # the button stays empty until set_options() says what can be ticked, so while the app loads

    def get(self):
        """[ALL], or the ticked options in list order."""
        return list(self.chosen)

    def set(self, chosen):
        """Tick these options. '(all)' among them, or none of them on offer, means '(all)'."""
        ticked = [option for option in self.options if option in chosen]
        self.chosen = [ALL] if ALL in chosen or not ticked else ticked
        self.show_choice()

    def set_options(self, options):
        """Offer these options; a ticked one that is no longer on offer drops out."""
        self.options = list(options)
        self.set(self.chosen)

    def choose(self, chosen):
        """Tick these options and use them, as closing the list does."""
        before = self.get()
        self.set(chosen)
        self.command(self.get() != before)

    def show_choice(self):
        """Show the ticked options on the dropdown, or how many there are if their names don't fit."""
        text = ", ".join(self.chosen)
        self.text.set(text if len(text) <= self.width else f"{len(self.chosen)} {self.noun}")

    def open(self, _event=None):
        """Open the list below the dropdown, with the current choice ticked."""
        if self.panel is not None:
            return "break"
        self.panel = panel = Toplevel(window)
        panel.overrideredirect(True)  # a plain list, without a title bar
        box = Frame(panel, bg="white", highlightthickness=1, highlightbackground="grey")
        box.pack(fill="both", expand=True)
        entries = [ALL] + self.options
        self.ticks = {}
        for index, option in enumerate(entries):
            self.ticks[option] = BooleanVar(value=self.chosen == [ALL] or option in self.chosen)
            Checkbutton(box, text=option, variable=self.ticks[option], command=lambda tick=option: self.tick(tick),
                        font=("Ariel",12), bg="white", activebackground="white", anchor="w", cursor="hand2"
                        ).grid(row=index % self.ROWS, column=index // self.ROWS, sticky="w", padx=(8, 12))
        Button(box, text="OK", command=self.close, font=("Ariel",10,"bold"), width=6, cursor="hand2"
               ).grid(row=self.ROWS, column=0, columnspan=(len(entries) - 1) // self.ROWS + 1,
                      sticky="e", padx=8, pady=(4, 8))
        panel.update_idletasks()
        width = max(panel.winfo_reqwidth(), self.button.winfo_width())
        below = self.button.winfo_rooty() + self.button.winfo_height()
        panel.geometry(f"{width}x{panel.winfo_reqheight()}+{self.button.winfo_rootx()}+{below}")
        panel.bind("<ButtonPress-1>", self.click)
        panel.bind("<Escape>", lambda event: self.close(apply=False))
        try:
            panel.grab_set()  # every click now comes to the list, so one outside it can close it
        except TclError:
            pass              # not on screen yet: then only OK or Escape close it
        panel.focus_force()
        return "break"

    def tick(self, option):
        """'(all)' ticks or unticks every box; unticking any other box unticks '(all)'."""
        if option == ALL:
            for tick in self.ticks.values():
                tick.set(self.ticks[ALL].get())
        elif not self.ticks[option].get():
            self.ticks[ALL].set(False)

    def click(self, event):
        """A click while the list is open: one outside the list closes it and uses the ticks."""
        target = self.panel.winfo_containing(event.x_root, event.y_root)
        if target is None or str(target.winfo_toplevel()) != str(self.panel):
            self.close()

    def close(self, apply=True):
        """Close the list. With apply, what is ticked becomes the choice."""
        if self.panel is None:
            return
        everything = self.ticks[ALL].get()
        ticked = [option for option in self.options if self.ticks[option].get()]
        self.panel.grab_release()
        self.panel.destroy()
        self.panel, self.ticks = None, {}
        if apply:
            self.choose([ALL] if everything else ticked)

foreign = ""
translation = ""
chosen_level = ""
chosen_file = ""      # the source file of the word on the card
card_side = None      # "front", "back", or None while no word is on the card
countdown_job = None  # the pending one-second step of the countdown

def card_sides():
    """(title, text) of the side shown first and of the side shown second."""
    where = f"{chosen_file}, {chosen_level}" if len(books) > 1 else chosen_level  # name the file in a mix
    foreign_side = (f"Foreign ({where})", foreign)
    translation_side = (f"Translation ({where})", translation)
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
    if SCOPES[scope()] == ALL_SHEET:
        reviewed.add(review_key(chosen_file, foreign, chosen_level))
    show_count()

def show_count():
    """
    Show between X and OK how many words there are in the ticked files and
    levels/groups, and how many of them are left ('12 out of 40 words left'). In
    'Words to learn': those still to learn in the chosen direction, out of every word
    there, learned ones too. In 'All Words': those not drawn yet in this round (see
    not_reviewed_yet; the card on show is drawn), out of all of them.
    """
    def ticked(words):
        return words if level_list.get() == [ALL] else words[words["level"].isin(level_list.get())]

    if SCOPES[scope()] == ALL_SHEET:
        cards = ticked(df_all)[[FILE_COLUMN, "foreign", "level"]].itertuples(index=False, name=None)
        drawn = [review_key(*card) in reviewed for card in cards]
        left, total = drawn.count(False), len(drawn)
    else:
        left, learn, archive = len(ticked(words_left(direction()))), ticked(df_learn), ticked(df_all)
        # every word: those in words_to_learn, and those learned both ways that are only in
        # words_to_learn_all (a word added by hand gets there only at the next start)
        known = set(map(tuple, learn[[FILE_COLUMN] + KEY_COLS].to_numpy()))
        total = len(learn) + sum(key not in known for key in map(tuple, archive[[FILE_COLUMN] + KEY_COLS].to_numpy()))
    count_label.config(text=f"{left} out of {total} {'word' if total == 1 else 'words'} left")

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
    remember_choice("direction", direction())
    if SCOPES[scope()] == LEARN_SHEET:
        if card_side is None or not this_word(current_words()).any():
            start_cards()
            return
        level_list.set_options(groups_of(current_words()))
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
        title_text = "No words in these files yet" if len(books) > 1 else "No words in this file yet"
        word_text = "Add some!"
    else:
        title_text, word_text = "No words left to learn", "Well done!"
        if not words_left(other_direction()).empty:
            word_text += " (More to learn in the other Direction)"
    canvas.itemconfig(canvas_image, image=front_img)
    set_card_text(title_text, word_text, "black")
    set_answer_buttons("disabled")
    show_count()

def get_word():
    """
    Show a new card: one of the ticked levels/groups at random, then a word in it, so
    every level comes up equally often. A level with the same name in several source
    files takes its words from all of them.
    """
    global foreign, translation, chosen_level, chosen_file
    rebuild_nested_dict()
    available_levels = sorted(nested_dict.keys(), key=group_order)
    if not available_levels:
        level_list.set_options([])
        show_empty_state()
        return

    ticked = level_list.get()
    candidates = available_levels if ticked == [ALL] else [group for group in ticked if group in available_levels]
    if not candidates:
        # The last word of the ticked levels/groups has just been learned.
        names = ", ".join(f"'{group}'" for group in ticked)
        messagebox.showinfo("Flashcards", f"No words left to learn in {names} ({direction()}).\n"
                                          "The app continues with all levels/groups.")
        level_list.set([ALL])
        candidates = available_levels
    level_list.set_options(available_levels)  # a ticked level without words left drops out

    choices = {level: nested_dict[level] for level in candidates}
    if SCOPES[scope()] == ALL_SHEET:
        choices = not_reviewed_yet(choices)
    chosen_level = random.choice(list(choices))
    new_word = random.choice(choices[chosen_level])
    foreign, translation, chosen_file = new_word["foreign"], new_word["translation"], new_word[FILE_COLUMN]
    show_front()

def review_key(file, word, level):
    """What the app notes of a card shown in 'All Words': its word, level and file, and the direction."""
    return file, word, level, direction()

def not_reviewed_yet(choices):
    """
    In 'All Words' each word comes up only once per session in each direction.
    choices: level -> its words, as get_word() picks from them. Returns only the words
    not shown yet, in the levels that still have some. Once every word in choices has
    been shown, a message says so and they all come up again, each once, in a new
    order; the word on the card is not the first of them.
    """
    def unseen(skip=None):
        shown = reviewed | {skip}
        left = {level: [word for word in words if review_key(word[FILE_COLUMN], word["foreign"], level) not in shown]
                for level, words in choices.items()}
        return {level: words for level, words in left.items() if words}

    left = unseen()
    if left:
        return left
    count = sum(len(words) for words in choices.values())
    for level, words in choices.items():
        reviewed.difference_update(review_key(word[FILE_COLUMN], word["foreign"], level) for word in words)
    if count == 1:
        return choices  # one word only: it simply comes again, without a message every time
    messagebox.showinfo("Flashcards", f"You have gone through all {count} words ({direction()}).\n"
                                      "They come up again now, each once, in a new order.")
    # the word just shown comes again later in the new round, not as its first card
    return unseen(skip=review_key(chosen_file, foreign, chosen_level)) or choices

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

def change_groups(changed):
    """The Level/Group list was closed: a new choice is remembered and shows a new card right away."""
    if changed:
        remember_choice("levels", level_list.get())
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

def read_rows(sheet):
    """Everything in a tab, row by row, up to its last row that holds anything; [] for no tab."""
    return sheet.get_all_values() if sheet is not None else []

def rows_of(tab):
    """
    Everything in one tab of the file contents that read_file() fetches (GRID), as
    read_rows() gives it: the text of each cell, up to the last row and column that
    hold anything. Cells that are only formatted count as empty.
    """
    rows = []
    for grid in tab.get("data", []):
        for row in grid.get("rowData", []):
            texts = [cell.get("formattedValue", "") for cell in row.get("values", [])]
            while texts and texts[-1] == "":
                texts.pop()
            rows.append(texts)
    while rows and not rows[-1]:
        rows.pop()
    width = max(map(len, rows), default=0)
    return [row + [""] * (width - len(row)) for row in rows]

def words_from_rows(rows, sheet, learned=False):
    """
    The words table in the rows read from a tab (sheet). A tab that does not exist
    yet (no rows) or has nothing in it counts as empty. Levels are kept as text, so
    they can be numbers or group names.
    Blank rows and rows without a word or a level are skipped.
    With learned=True (the words_to_learn tab) the table also gets a column per
    direction: 'yes' (in any case) counts as learned, anything else as not yet;
    a missing column counts as nothing learned yet.
    """
    columns = LEARN_COLUMNS if learned else COLUMNS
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

def write_words(book, sheet_title, words, sheet, used_rows=None):
    """
    Replace the contents of one tab with a words table and return the tab. The caller
    passes the tab it has looked up already, or None when the file has not got it:
    then it is created. used_rows is how many rows held anything when the tab was
    read; rows below the new list are blanked up to there (without it: to the end).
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
    old_rows = sheet.row_count if used_rows is None else used_rows
    blanks = [[""] * len(columns)] * max(0, old_rows - len(values))
    sheet.update(values + blanks, range_name="A1")
    return sheet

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

def copy_new_words(book, learn, archive):
    """
    Copy the words of a words_to_learn table that its words_to_learn_all table lacks
    (by KEY_COLS) into it, in the sheet too. Returns the new archive table and how
    many words were copied.
    """
    known = keys_of(archive)
    new_rows = pd.Series([key not in known for key in map(tuple, learn[KEY_COLS].to_numpy())],
                         dtype=bool, index=learn.index)
    missing = learn.loc[new_rows, COLUMNS].copy()
    if missing.empty:
        return archive, 0
    archive = missing.reset_index(drop=True) if archive.empty else pd.concat([archive, missing], ignore_index=True)
    archive = archive.drop_duplicates(subset=KEY_COLS).reset_index(drop=True)
    write_words(book, ALL_SHEET, archive, open_sheet(book, ALL_SHEET))
    print(f"Copied {len(missing)} new word(s) from {LEARN_SHEET} to {ALL_SHEET} in '{book.title}'.")
    return archive, len(missing)

def connect():
    """Log in to Google and find the source files; returns (client, languages). Runs in the background."""
    google = gspread.service_account(filename=KEY_FILE)
    return google, find_languages(google)

def read_file(key):
    """
    Open one source file and read both tabs, fill in missing tabs and copy its new
    words into 'words_to_learn_all'. Returns (book, words_to_learn table,
    words_to_learn_all table, words_to_learn tab). Runs in the background, so it
    touches nothing of the window.
    """
    # Opening the file and reading all its tabs at the same time: the two calls to
    # Google take as long as one.
    with futures.ThreadPoolExecutor() as calls:
        opening = calls.submit(client.open_by_key, key)
        reading = calls.submit(client.http_client.fetch_sheet_metadata, key, GRID)
        book, contents = opening.result(), reading.result()
    tabs, rows = {}, {}
    for tab in contents["sheets"]:
        title = tab["properties"]["title"]
        tabs[title] = gspread.Worksheet(book, tab["properties"], book.id, book.client)  # as book.worksheets() does
        rows[title] = rows_of(tab)
    archive = words_from_rows(rows.get(ALL_SHEET, []), tabs.get(ALL_SHEET))
    learn = words_from_rows(rows.get(LEARN_SHEET, []), tabs.get(LEARN_SHEET), learned=True)

    # Neither tab has to exist yet: in a new file you only fill in
    # 'words_to_learn', and 'words_to_learn_all' is filled from it below.
    if LEARN_SHEET not in tabs:
        learn = with_learned_columns(archive)
        tabs[LEARN_SHEET] = write_words(book, LEARN_SHEET, learn, None)
    if ALL_SHEET not in tabs:
        write_words(book, ALL_SHEET, archive, None)
    archive, _copied = copy_new_words(book, learn, archive)
    return book, learn, archive, tabs[LEARN_SHEET]

def load_files(names):
    """
    Load these source files fresh, all at the same time (see read_file). A file that
    cannot be loaded is left out, and one message lists every such file.
    """
    jobs = {name: google_calls.submit(read_file, languages[name]) for name in names}
    wait_for(jobs.values())
    problems = []
    for name, job in jobs.items():
        if job.exception() is not None:
            forget_file(name)
            problems.append(f"Could not load '{FILE_PREFIX}{name}':\n{job.exception()}")
            continue
        book, learn, archive, learn_tab = job.result()
        books[name], learn_lists[name], saved_lists[name], all_lists[name] = book, learn, learn, archive
        learn_tabs[name] = learn_tab  # saves use it without looking it up again
    combine_files()
    if problems:
        messagebox.showerror("Flashcards", "\n\n".join(problems))

def wait_for(jobs):
    """
    Wait until these jobs (futures of google_calls) are done. Meanwhile the window
    keeps drawing itself and can be moved, but shows a busy cursor and takes no
    clicks. Closing the window meanwhile ends the app.
    """
    try:
        window.tk.call("tk", "busy", "hold", window)
        while futures.wait(jobs, timeout=0.02).not_done:
            window.update()
        window.tk.call("tk", "busy", "forget", window)
    except TclError:  # the window is gone
        raise SystemExit from None

def change_files(changed):
    """
    The Source File list was closed: drop the files no longer ticked, load the ticked
    ones that are not loaded (just ticked, or not loadable last time) and show a card
    from the new mix. A new choice is remembered for the next start.
    """
    wait_for_saves()  # the answers of the files on show go into their sheets first
    if changed:
        remember_choice("source_files", file_list.get())
    wanted = chosen_files()
    dropped = [name for name in books if name not in wanted]
    for name in dropped:
        forget_file(name)
    missing = [name for name in wanted if name not in books]
    load_files(missing)
    if dropped or missing:
        start_cards()

def forget_file(name):
    """Drop everything the app holds of a source file."""
    for tables in (books, learn_lists, saved_lists, all_lists, learn_tabs):
        tables.pop(name, None)

def chosen_files():
    """The source files ticked in the Source File list; '(all)' stands for every one."""
    return list(languages) if file_list.get() == [ALL] else file_list.get()

def read_settings():
    """What SETTINGS_FILE remembers from the last use; empty if the app was not used before or the file is damaged."""
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as file:
            remembered = json.load(file)
    except (OSError, ValueError):
        return {}  # start as if new
    return remembered if isinstance(remembered, dict) else {}

def remembered_names(key):
    """The names ticked in a list ('source_files' or 'levels') when you last chose in it; empty if none."""
    names = settings.get(key)
    return [name for name in names if isinstance(name, str)] if isinstance(names, list) else []

def remembered_option(key, options):
    """The Scope or Direction you last chose; the first option if none is remembered."""
    options = list(options)
    return settings[key] if settings.get(key) in options else options[0]

def remembered_files():
    """The source files ticked when the app was last used, as far as they still exist."""
    names = remembered_names("source_files")
    return [ALL] if ALL in names else [name for name in names if name in languages]

def remember_choice(key, value):
    """
    Remember one of your choices ('source_files', 'levels', 'scope' or 'direction')
    in SETTINGS_FILE, so the next start begins with it. Only your own choices are
    written: when the app changes the Level/Group list itself (a level has run out,
    a file could not be loaded) the remembered levels stay as they are.
    """
    settings[key] = value
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as file:
            json.dump(settings, file, ensure_ascii=False, indent=2)
    except OSError:
        pass  # not being able to remember a choice must not stop the app

def combine_files():
    """df_learn and df_all: the words of every loaded source file together, each with its file."""
    global df_learn, df_all
    df_learn = combined(learn_lists, LEARN_COLUMNS)
    df_all = combined(all_lists, COLUMNS)

def combined(tables, columns):
    """One table of several files' words, in file order, with a FILE_COLUMN naming each word's file."""
    parts = [tables[name].assign(**{FILE_COLUMN: name}) for name in languages
             if name in tables and not tables[name].empty]
    return pd.concat(parts, ignore_index=True) if parts else empty_words(columns + [FILE_COLUMN])

def change_scope(_scope):
    remember_choice("scope", scope())
    start_cards()

def start_cards():
    """After the source files or the scope changed: reload the Level/Group list and show a card."""
    level_list.set_options(groups_of(current_words()))  # ticked levels that are gone drop out
    set_answer_buttons("normal")
    get_word()

def current_words():
    """
    The words the cards come from: the tab chosen in the Scope dropdown. In
    'Words to learn' only the words not yet learned in the chosen direction.
    """
    return df_all if SCOPES[scope()] == ALL_SHEET else words_left(direction())

def this_word(words=None):
    """Which rows of a words table hold the word on the card: this word at this level
    only (the same word may be listed at another level with another meaning), and in a
    table of several files only in its own file. Without a table it looks in df_learn,
    the list the cards come from."""
    if words is None:
        words = df_learn
    rows = (words["foreign"] == foreign) & (words["level"] == chosen_level)
    if FILE_COLUMN in words.columns:
        rows &= words[FILE_COLUMN] == chosen_file
    return rows

class Save:
    """One answer to save: change() of save_learn, for the words_to_learn tab of one source file."""
    def __init__(self, name, change, problem):
        self.name, self.book, self.change, self.problem = name, books[name], change, problem

def save_learn(change, problem):
    """
    Save a change to the 'words_to_learn' tab of the file the word on the card comes
    from. change() gets a words_to_learn table and returns the changed table, or None
    when there is nothing to change.
    The app takes the change at once, so the next card can show right away, and saves
    it in the background, one save after another. Each save reads the tab first and
    makes the change in what it holds then, so words and marks you edited there by
    hand are kept. If a save fails, 'problem' and the error are shown and the change
    is taken back: the word is on the list again.
    """
    save = Save(chosen_file, change, problem)
    pending_saves.append(save)
    show_answers(save.name)
    save_queue.put(save)
    watch_saves()

def show_answers(name):
    """learn_lists[name]: the file's words_to_learn as the sheet last held it, with the answers not saved yet."""
    words = saved_lists[name]
    for save in pending_saves:
        if save.name == name:
            changed = save.change(words)
            words = words if changed is None else changed
    learn_lists[name] = words
    combine_files()

def save_in_background():
    """The save thread: runs the saves one after another. It never touches the window."""
    while True:
        save = save_queue.get()
        try:
            finished_saves.put((save, write_save(save), None))
        except Exception as error:
            finished_saves.put((save, None, error))
        finally:
            save_queue.task_done()

def write_save(save):
    """
    Read the tab, make the change and write it back; returns what the tab holds then.
    The tab kept from before is used without looking it up; if that fails (it may have
    been deleted, renamed or resized by hand) the tab is looked up and the save tried once more.
    """
    sheet = learn_tabs.get(save.name)
    if sheet is not None:
        try:
            return change_tab(save, sheet)
        except Exception:
            pass
    return change_tab(save, open_sheet(save.book, LEARN_SHEET))  # deleted by hand: counts as an empty tab

def change_tab(save, sheet):
    """One try of write_save on this tab (None: the file has not got it)."""
    rows = read_rows(sheet)
    words = words_from_rows(rows, sheet, learned=True)
    changed = save.change(words)
    if changed is not None:
        sheet = write_words(save.book, LEARN_SHEET, changed, sheet, used_rows=len(rows))
        words = changed
    if sheet is not None:
        learn_tabs[save.name] = sheet
    return words

def watch_saves():
    """Look in a moment whether saves have finished."""
    global save_check
    if save_check is None:
        save_check = window.after(SAVE_CHECK_MS, check_saves)

def check_saves():
    global save_check
    save_check = None
    take_finished_saves()
    if pending_saves:
        watch_saves()

def take_finished_saves():
    """
    Take in the saves that have finished: the file's list becomes what its sheet holds
    now, with the answers still to save on top. A save that failed is shown, and its
    change is gone from the list. The card makes way if its word has left the list
    meanwhile (edited by hand), and an empty card shows a word again if there is one.
    """
    global save_check
    names, problems = set(), []
    while True:
        try:
            save, words, error = finished_saves.get_nowait()
        except queue.Empty:
            break
        pending_saves.remove(save)
        if save.name not in saved_lists:
            continue  # the file is no longer ticked
        names.add(save.name)
        if error is None:
            saved_lists[save.name] = words
        else:
            problems.append(f"{save.problem}\n{error}")
    if not pending_saves and save_check is not None:
        window.after_cancel(save_check)
        save_check = None
    if not names:
        return
    for name in names:
        show_answers(name)
    if problems:
        messagebox.showerror("Flashcards", "\n\n".join(problems))
    if card_side is None:
        if not current_words().empty:
            start_cards()
    elif not this_word(current_words()).any():
        get_word()
    show_count()  # a failed save brings its word back; a word added by hand comes in

def wait_for_saves():
    """Wait until every answer is saved, and take in the results."""
    if pending_saves:
        save_queue.join()
        take_finished_saves()

def close_app():
    """Closing the window: the answers not saved yet are saved first."""
    if pending_saves:
        window.title("Flashcards - saving...")
        window.update_idletasks()
        wait_for_saves()
    window.destroy()

def set_answer_buttons(state):
    """Switch the green OK and the red X on ('normal') or off ('disabled')."""
    right_button.config(state=state)
    wrong_button.config(state=state)

def answer(action):
    """
    A click on OK or X. The second click of a double-click comes within
    DOUBLE_CLICK_PAUSE of the first and is ignored, so it does not answer the next
    card as well.
    """
    global answers_open_at
    now = time.monotonic()
    if now < answers_open_at:
        return
    answers_open_at = now + DOUBLE_CLICK_PAUSE
    action()

def remove_word():
    """
    Green OK: in 'Words to learn' the word is learned in the chosen direction,
    which is saved as 'yes' in its column. Learned both ways, it leaves the list.
    """
    if card_side is None:
        return  # no word on the card
    if SCOPES[scope()] == ALL_SHEET:
        # Reviewing 'All Words' never deletes anything: that tab keeps every word.
        get_word()
        return
    word, level_text, way = foreign, chosen_level, direction()  # this card's, also when it is saved later

    def learn(words):
        rows = (words["foreign"] == word) & (words["level"] == level_text)
        if not rows.any():
            return None  # the word is no longer in the tab: don't put it back there
        words = words.copy()
        words.loc[rows, way] = LEARNED
        learned_both_ways = (words[DIRECTIONS] == LEARNED).all(axis=1)
        return words[~learned_both_ways].reset_index(drop=True)

    save_learn(learn, "Your progress could not be saved to Google Sheets, so the word stays in the list:")
    get_word()

def wrong_answer():
    """Red X: show the next card. In 'All Words', also put the word back on the learning list
    for the chosen direction."""
    if card_side is None:
        return  # no word on the card
    if SCOPES[scope()] == ALL_SHEET:
        relearn_word()
    get_word()

def relearn_word():
    """
    Put the word on the card back on the 'words_to_learn' tab for the chosen
    direction: clear its 'yes' there, or add the word again if it has left the
    list (then it was learned both ways, so the other direction stays learned).
    A word that is to learn this way already needs no save: nothing is written.
    """
    rows = this_word()
    if rows.any() and not (df_learn.loc[rows, direction()] == LEARNED).any():
        return  # still to learn this way: nothing to read and nothing to save
    # this card's word, also when it is saved later
    word, meaning, level_text, way, other_way = foreign, translation, chosen_level, direction(), other_direction()

    def put_back(words):
        rows = (words["foreign"] == word) & (words["level"] == level_text)
        if rows.any():
            if not (words.loc[rows, way] == LEARNED).any():
                return None  # it is to learn this way in the tab already
            words = words.copy()
            words.loc[rows, way] = ""
            return words
        word_row = pd.DataFrame([{"foreign": word, "translation": meaning, "level": level_text,
                                  way: "", other_way: LEARNED}])[LEARN_COLUMNS]
        return word_row if words.empty else pd.concat([words, word_row], ignore_index=True)

    save_learn(put_back, "The word could not be put back on your learning list:")

def rebuild_nested_dict():
    global nested_dict
    nested_dict = {}

    for level_name, words in current_words().groupby('level'):
        nested_dict[level_name] = words.drop(columns='level').to_dict(orient='records')


##Buttons
right_image = load_image("right.png")
right_button = Button(image=right_image, highlightthickness=0, command=lambda: answer(remove_word))
right_button.grid(row=3, column=1)

wrong_image = load_image("wrong.png")
wrong_button = Button(image=wrong_image, highlightthickness=0, command=lambda: answer(wrong_answer))
wrong_button.grid(row=3, column=0)

# How many words are left (see show_count): in the middle of the row of X and OK, between them
count_label = Label(text="", font=COUNT_FONT, fg=COUNTDOWN_COLOR, bg=BACKGROUND_COLOR)
count_label.grid(row=3, column=0, columnspan=2)

nested_dict = {}
reviewed = set()  # All Words: review_key() of each card shown this session (see not_reviewed_yet)
books = {}        # source file -> its Google Sheet, for every ticked file that is loaded
learn_lists = {}  # source file -> its words_to_learn table as the cards use it: with the answers not saved yet
saved_lists = {}  # source file -> its words_to_learn table as the sheet held it at the last load or save
all_lists = {}    # source file -> its words_to_learn_all table
learn_tabs = {}   # source file -> its words_to_learn tab, kept so a save need not look it up
pending_saves = []              # the answers not saved yet, oldest first
save_queue = queue.Queue()      # the answers for the save thread
finished_saves = queue.Queue()  # (save, words in the tab afterwards, error) back from the save thread
save_check = None               # the window's next look at finished saves
answers_open_at = 0.0           # OK and X ignore clicks until then (see answer)
# The threads that load the source files, four files at a time: each of them makes two
# calls to Google at once, and requests keeps ten connections to Google open.
google_calls = futures.ThreadPoolExecutor(max_workers=4)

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

settings = read_settings()
selected_scope = StringVar(value=remembered_option("scope", SCOPES))
selected_direction = StringVar(value=remembered_option("direction", DIRECTIONS))
selected_timer = StringVar(value=TIMER_STOPPED)
file_list = TickList(controls, 0, "Source File:", change_files, "files")
scope_button = add_toggle(controls, 1, "Scope:", selected_scope, SCOPES, change_scope)
level_list = TickList(controls, 2, "Level/Group:", change_groups, "levels")
direction_button = add_toggle(card_controls, 0, "Direction:", selected_direction, DIRECTIONS, change_direction, width=22)
timer_dropdown = add_control(card_controls, 1, "Time in Seconds:", selected_timer, TIMER_OPTIONS, change_timer, width=24)

threading.Thread(target=save_in_background, daemon=True).start()
window.protocol("WM_DELETE_WINDOW", close_app)

# The window shows right away; connecting to Google and reading your words take a few seconds.
set_card_text("", "Loading your words...", "black")
center_window()
window.update()
try:
    import gspread
    connecting = google_calls.submit(connect)  # goes on while pandas is imported
    import pandas as pd
except ImportError:
    window.destroy()  # Flashcards.pyw names the missing package in a message box of its own
    raise
df_all, df_learn = empty_words(COLUMNS + [FILE_COLUMN]), empty_words(LEARN_COLUMNS + [FILE_COLUMN])
wait_for([connecting])
if connecting.exception() is not None:
    give_up(f"Could not connect to Google Sheets:\n{connecting.exception()}")
client, languages = connecting.result()
if not languages:
    give_up(f"No Google Sheet named '{FILE_PREFIX}<name>' is shared with the app yet.\n\n"
            "See 'Google Sheets setup' in the README.")

file_list.set_options(languages)
file_list.set(remembered_files() or [next(iter(languages))])  # as ticked last time, else the first file
load_files(chosen_files())
level_list.set_options(groups_of(current_words()))
level_list.set(remembered_names("levels"))  # as ticked last time, as far as they still have words; else (all)
# What the app remembers from now on: what it started with, changed by each choice you make.
settings = {"source_files": file_list.get(), "levels": remembered_names("levels") or [ALL],
            "scope": scope(), "direction": direction()}
start_cards()

window.mainloop()
