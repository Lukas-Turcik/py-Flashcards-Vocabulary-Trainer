BACKGROUND_COLOR = "#B1DDC6"

import os
import re
from tkinter import *
from tkinter import messagebox

import random

import gspread
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, "service_account.json")  # Google key of the app's service account
FILE_PREFIX = "flash_"            # every Google Sheet named flash_<language> is one source file
LEARN_SHEET = "words_to_learn"    # tab with the words still to learn
ALL_SHEET = "words_to_learn_all"  # tab with every word ever added (filled automatically)
SCOPES = {"Words to Learn": LEARN_SHEET, "All Words": ALL_SHEET}  # Scope dropdown -> tab
ALL_GROUPS = "(all)"              # Level/Group choice that mixes every level and group
COLUMNS = ["foreign", "translation", "level"]
KEY_COLS = ["foreign", "level"]  # a word is identified by its spelling *and* its level/group
FLIP_TIME_IN_SECONDS = 5

# ---------------------------- UI SETUP ------------------------------- #
window = Tk()
window.title("Flashy")
window.config(padx=50, pady=50,bg=BACKGROUND_COLOR)
# window.config(width=900, height=626)
controls = Frame(window, bg=BACKGROUND_COLOR)
controls.grid(row=0, column=0, columnspan=2, pady=(0, 10))
canvas = Canvas(height=526, width=800)
front_img = PhotoImage(file=os.path.join(BASE_DIR, "images", "card_front.png"))
back_img = PhotoImage(file=os.path.join(BASE_DIR, "images", "card_back.png"))
canvas_image = canvas.create_image(400, 263, image=front_img)
title = canvas.create_text(400,150,text="Title",font=("Ariel",30,"italic"))
word = canvas.create_text(400,263,text="Word",font=("Ariel",40,"bold"))
canvas.config(bg=BACKGROUND_COLOR, highlightthickness=0)
canvas.grid(row=1, column=0,columnspan = 2)

def add_control(column, label, variable, options, command):
    """A label with a dropdown below it, in the row above the card."""
    Label(controls, text=label, font=("Ariel",12), bg=BACKGROUND_COLOR).grid(row=0, column=column, sticky="w", padx=10)
    dropdown = OptionMenu(controls, variable, *options, command=command)
    dropdown.config(font=("Ariel",14,"bold"), width=16)
    dropdown.grid(row=1, column=column, padx=10)
    return dropdown

def flip_card():
    canvas.itemconfig(canvas_image, image=back_img)
    canvas.itemconfig(word, text=translation, fill="white")
    canvas.itemconfig(title, text=f"Translation ({chosen_level})", fill="white")

foreign = ""
translation = ""
chosen_level = ""

def show_empty_state():
    """Show a final card instead of crashing when there are no words to show."""
    if SCOPES[scope()] == ALL_SHEET:
        title_text, word_text = "No words in this file yet", "Add some!"
    else:
        title_text, word_text = "No words left to learn", "Well done!"
    canvas.itemconfig(canvas_image, image=front_img)
    canvas.itemconfig(title, text=title_text, fill="black")
    canvas.itemconfig(word, text=word_text, fill="black")
    right_button.config(state="disabled")
    wrong_button.config(state="disabled")

def get_word():
    global foreign
    global translation
    global flip_timer
    global nested_dict
    global chosen_level
    rebuild_nested_dict()
    available_levels = sorted(nested_dict.keys(), key=group_order)
    window.after_cancel(flip_timer)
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
        messagebox.showinfo("Flashy", f"No words left in '{level()}'.\nThe app continues with all levels/groups.")
        selected_level.set(ALL_GROUPS)
        chosen_level = random.choice(available_levels)
    set_group_options(available_levels)

    count = len(nested_dict[chosen_level])
    print(f"Count of dict: {count}")
    random_item = random.randint(0, count - 1)
    print(f"random_item = {random_item}")
    print(f"Level/Group: {chosen_level}")
    # print(nested_dict[chosen_level][random_item])
    new_word_foreign = nested_dict[chosen_level][random_item]["foreign"]
    new_word_translation = nested_dict[chosen_level][random_item]["translation"]
    canvas.itemconfig(word, text=new_word_foreign,fill="black")
    canvas.itemconfig(title, text=f"Foreign word ({chosen_level})",fill="black")
    canvas.itemconfig(canvas_image, image=front_img)
    foreign = new_word_foreign
    translation = new_word_translation
    flip_timer = window.after(FLIP_TIME_IN_SECONDS*1000, flip_card)


# ---------------------------- Levels and groups ------------------------------- #
def normalise_level(text):
    """'2.0' (how a number may come out of a sheet) becomes '2'; text stays as it is."""
    return text.split(".")[0] if re.fullmatch(r"-?\d+\.0+", text) else text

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

def empty_words():
    return pd.DataFrame({name: pd.Series(dtype="object") for name in COLUMNS})

def read_words(sheet):
    """
    Read one tab into a words table. A tab that does not exist yet (None) counts
    as empty. Levels are kept as text, so they can be numbers or group names.
    Blank rows and rows without a word or a level are skipped.
    """
    rows = sheet.get_all_values() if sheet is not None else []
    if not rows:
        return empty_words()
    words = pd.DataFrame(rows[1:], columns=[str(name).strip().lower() for name in rows[0]])
    missing_columns = [name for name in COLUMNS if name not in words.columns]
    if missing_columns:
        raise ValueError(f"The first row of the tab '{sheet.title}' must name the columns "
                         f"{', '.join(COLUMNS)} (missing: {', '.join(missing_columns)}).")
    words = words[COLUMNS].astype(str).apply(lambda column: column.str.strip())
    words["level"] = words["level"].map(normalise_level)
    usable = (words["foreign"] != "") & (words["level"] != "")
    skipped = words[~usable & ((words["foreign"] != "") | (words["translation"] != ""))]
    if not skipped.empty:
        print(f"Skipped {len(skipped)} row(s) in '{sheet.title}' without a word or a level.")
    return words[usable].reset_index(drop=True)

def write_words(book, sheet_title, words):
    """Replace the contents of one tab with a words table, creating the tab if needed."""
    try:
        sheet = book.worksheet(sheet_title)
    except gspread.WorksheetNotFound:
        sheet = book.add_worksheet(title=sheet_title, rows=1000, cols=len(COLUMNS))
    values = [COLUMNS] + [[row.foreign, row.translation, level_cell(row.level)] for row in words.itertuples()]
    if len(values) > sheet.row_count:
        sheet.add_rows(len(values) - sheet.row_count)
    # Blank out what is left below the new list in the same call, so the tab is
    # never empty half-way through a save.
    blanks = [[""] * len(COLUMNS)] * (sheet.row_count - len(values))
    sheet.update(values + blanks, range_name="A1")

def keys_of(df):
    """The (foreign, level) pairs of a words table, as a set."""
    return set(map(tuple, df[KEY_COLS].to_numpy()))

def sync_to_all():
    """
    Add any missing rows (by KEY_COLS) from the 'words_to_learn' tab (df_learn)
    to the 'words_to_learn_all' tab (df_all). Updates both the sheet and memory.
    Returns the number of rows added to df_all.
    """
    global df_all, df_learn

    # Identify rows in df_learn that are not yet in df_all
    known = keys_of(df_all)
    missing = df_learn[[key not in known for key in map(tuple, df_learn[KEY_COLS].to_numpy())]].copy()

    if not missing.empty:
        # Update df_all in memory
        if df_all.empty:
            df_all = missing.reset_index(drop=True)
        else:
            df_all = pd.concat([df_all, missing], ignore_index=True)
        # Deduplicate on the same key
        df_all = df_all.drop_duplicates(subset=KEY_COLS).reset_index(drop=True)
        # Save the result back to the sheet
        write_words(book, ALL_SHEET, df_all)
        print(f"✅ Synced {len(missing)} new item(s) from {LEARN_SHEET} → {ALL_SHEET}.")
    else:
        print("ℹ️ No new words to sync — both tabs are up to date.")

    return len(missing)

def load_language(language):
    """Open a source file (Google Sheet), fill in missing tabs and show its first card."""
    global book, df_all, df_learn
    try:
        book = client.open_by_key(languages[language])
        tabs = {sheet.title: sheet for sheet in book.worksheets()}
        df_all = read_words(tabs.get(ALL_SHEET))
        df_learn = read_words(tabs.get(LEARN_SHEET))

        # Neither tab has to exist yet: in a new file you only fill in
        # 'words_to_learn', and 'words_to_learn_all' is filled from it below.
        if LEARN_SHEET not in tabs:
            df_learn = df_all.copy()
            write_words(book, LEARN_SHEET, df_learn)
        if ALL_SHEET not in tabs:
            write_words(book, ALL_SHEET, df_all)
        sync_to_all()
    except Exception as error:
        df_all, df_learn = empty_words(), empty_words()
        messagebox.showerror("Flashy", f"Could not load '{FILE_PREFIX}{language}':\n{error}")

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
    """The words the cards come from: the tab chosen in the Scope dropdown."""
    return df_all if SCOPES[scope()] == ALL_SHEET else df_learn

def remove_word():
    global df_learn
    global foreign
    if SCOPES[scope()] == ALL_SHEET:
        # Reviewing 'All Words' never deletes anything: that tab keeps every word.
        get_word()
        return
    print(f"removed word: {foreign} (level/group {chosen_level})")
    # Drop this word at this level only: the same word may be listed at
    # another level with another meaning.
    keep = (df_learn["foreign"] != foreign) | (df_learn["level"] != chosen_level)
    try:
        write_words(book, LEARN_SHEET, df_learn[keep])
    except Exception as error:
        messagebox.showerror("Flashy", f"Your progress could not be saved to Google Sheets, "
                                       f"so the word stays in the list:\n{error}")
        return
    df_learn = df_learn[keep].copy()
    get_word()

def wrong_answer():
    """Red X: show the next card. In 'All Words', also put the word back on the learning list."""
    if SCOPES[scope()] == ALL_SHEET and not relearn_word():
        return
    get_word()

def relearn_word():
    """
    Add the word on the card back to the 'words_to_learn' tab, unless it is
    there already. Returns False if it could not be saved.
    """
    global df_learn
    if (foreign, chosen_level) in keys_of(df_learn):
        return True
    word_row = pd.DataFrame([{"foreign": foreign, "translation": translation, "level": chosen_level}])
    updated = word_row if df_learn.empty else pd.concat([df_learn, word_row], ignore_index=True)
    try:
        write_words(book, LEARN_SHEET, updated)
    except Exception as error:
        messagebox.showerror("Flashy", f"The word could not be put back on your learning list:\n{error}")
        return False
    df_learn = updated
    print(f"put back to learn: {foreign} (level/group {chosen_level})")
    return True

def rebuild_nested_dict():
    global nested_dict
    nested_dict = {}

    for level_name, words in current_words().groupby('level'):
        nested_dict[level_name] = words.drop(columns='level').to_dict(orient='records')


##Buttons
right_image = PhotoImage(file=os.path.join(BASE_DIR, "images", "right.png"))
right_button = Button(image=right_image, highlightthickness=0,command=remove_word)
right_button.grid(row=2, column=1)

wrong_image = PhotoImage(file=os.path.join(BASE_DIR, "images", "wrong.png"))
wrong_button = Button(image=wrong_image, highlightthickness=0,command=wrong_answer)
wrong_button.grid(row=2, column=0)

nested_dict = {}
df_all, df_learn = empty_words(), empty_words()

def level():
    return selected_level.get()

def scope():
    return selected_scope.get()

def give_up(message):
    """Show a start-up problem and close the app."""
    window.withdraw()
    messagebox.showerror("Flashy", message)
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
language_dropdown = add_control(0, "Source file:", selected_language, languages, load_language)
scope_dropdown = add_control(1, "Scope:", selected_scope, SCOPES, change_scope)
level_dropdown = add_control(2, "Level/Group:", selected_level, [ALL_GROUPS], choose_group)

flip_timer = window.after(FLIP_TIME_IN_SECONDS*1000, flip_card)

load_language(selected_language.get())

# print(foreign)
# print(translation)


window.mainloop()
