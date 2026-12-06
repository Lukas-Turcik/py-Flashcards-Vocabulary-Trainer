BACKGROUND_COLOR = "#B1DDC6"

import os
from tkinter import *
from tkinter import messagebox

import random

import gspread
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, "service_account.json")  # Google key of the app's service account
FILE_PREFIX = "flash_"            # every Google Sheet named flash_<language> is one language
LEARN_SHEET = "words_to_learn"    # tab with the words still to learn
ALL_SHEET = "words_to_learn_all"  # tab with every word ever added (filled automatically)
COLUMNS = ["foreign", "translation", "level"]
KEY_COLS = ["foreign", "level"]  # a word is identified by its spelling *and* its level
FLIP_TIME_IN_SECONDS = 5

# ---------------------------- UI SETUP ------------------------------- #
window = Tk()
window.title("Flashy")
window.config(padx=50, pady=50,bg=BACKGROUND_COLOR)
# window.config(width=900, height=626)
canvas = Canvas(height=526, width=800)
front_img = PhotoImage(file=os.path.join(BASE_DIR, "images", "card_front.png"))
back_img = PhotoImage(file=os.path.join(BASE_DIR, "images", "card_back.png"))
canvas_image = canvas.create_image(400, 263, image=front_img)
title = canvas.create_text(400,150,text="Title",font=("Ariel",30,"italic"))
word = canvas.create_text(400,263,text="Word",font=("Ariel",40,"bold"))
canvas.config(bg=BACKGROUND_COLOR, highlightthickness=0)
canvas.grid(row=1, column=0,columnspan = 2)

def flip_card():
    canvas.itemconfig(canvas_image, image=back_img)
    canvas.itemconfig(word, text=translation, fill="white")
    canvas.itemconfig(title, text=f"Translation, level: {int(chosen_level)}", fill="white")

foreign = ""
translation = ""
chosen_level = ""

def show_empty_state():
    """Show a final card instead of crashing when no words are left to learn."""
    canvas.itemconfig(canvas_image, image=front_img)
    canvas.itemconfig(title, text="No words left to learn", fill="black")
    canvas.itemconfig(word, text="Well done!", fill="black")
    right_button.config(state="disabled")
    wrong_button.config(state="disabled")

def get_word():
    global foreign
    global translation
    global flip_timer
    global nested_dict
    global chosen_level
    rebuild_nested_dict()
    available_levels = sorted(nested_dict.keys())
    window.after_cancel(flip_timer)
    if not available_levels:
        show_empty_state()
        return

    if level() == "all" or level() == "Choose a level/all":
        chosen_level = random.choice(available_levels)
    elif int(level()) in available_levels:
        chosen_level = int(level())
    else:
        # Either the level has never been in this language, or its last word has just been learned.
        if chosen_level not in available_levels:
            chosen_level = random.choice(available_levels)
        messagebox.showwarning("Warning", f"There are no words left for level {int(level())} in this language.\nThe app will continue with level {int(chosen_level)}.\nPlease choose an existing level from the dropdown.")

    count = len(nested_dict[chosen_level])
    print(f"Count of dict: {count}")
    random_item = random.randint(0, count - 1)
    print(f"random_item = {random_item}")
    print(f"Level: {int(chosen_level)}")
    # print(nested_dict[chosen_level][random_item])
    new_word_foreign = nested_dict[chosen_level][random_item]["foreign"]
    new_word_translation = nested_dict[chosen_level][random_item]["translation"]
    canvas.itemconfig(word, text=new_word_foreign,fill="black")
    canvas.itemconfig(title, text=f"Foreign word, level: {int(chosen_level)}",fill="black")
    canvas.itemconfig(canvas_image, image=front_img)
    foreign = new_word_foreign
    translation = new_word_translation
    flip_timer = window.after(FLIP_TIME_IN_SECONDS*1000, flip_card)

selected_level = StringVar()
selected_level.set("Choose a level/all")  # Default value

# List of options
options = ["1", "2", "3", "4","5","all"]

dropdown = OptionMenu(window, selected_level, *options)
dropdown.config(font=("Ariel",20,"bold"))
dropdown.grid(row=0,column=1)


# ---------------------------- Google Sheets ------------------------------- #
def find_languages(client):
    """Map language name -> file id for every Google Sheet named flash_<language>."""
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
    return pd.DataFrame({"foreign": pd.Series(dtype="object"),
                         "translation": pd.Series(dtype="object"),
                         "level": pd.Series(dtype="int64")})

def read_words(sheet):
    """
    Read one tab into a words table. A tab that does not exist yet (None) counts
    as empty. Blank rows and rows without a whole-number level are skipped.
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
    words["level"] = pd.to_numeric(words["level"], errors="coerce")
    usable = (words["foreign"] != "") & (words["level"] % 1 == 0)
    skipped = words[~usable & ((words["foreign"] != "") | (words["translation"] != ""))]
    if not skipped.empty:
        print(f"Skipped {len(skipped)} row(s) in '{sheet.title}' without a word or a whole-number level.")
    words = words[usable].copy()
    words["level"] = words["level"].astype(int)
    return words.reset_index(drop=True)

def write_words(book, sheet_title, words):
    """Replace the contents of one tab with a words table, creating the tab if needed."""
    try:
        sheet = book.worksheet(sheet_title)
    except gspread.WorksheetNotFound:
        sheet = book.add_worksheet(title=sheet_title, rows=1000, cols=len(COLUMNS))
    values = [COLUMNS] + [[row.foreign, row.translation, int(row.level)] for row in words.itertuples()]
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
    """Open the Google Sheet of a language, fill in missing tabs and show its first card."""
    global book, df_all, df_learn
    try:
        book = client.open_by_key(languages[language])
        tabs = {sheet.title: sheet for sheet in book.worksheets()}
        df_all = read_words(tabs.get(ALL_SHEET))
        df_learn = read_words(tabs.get(LEARN_SHEET))

        # Neither tab has to exist yet: in a new language file you only fill in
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

    right_button.config(state="normal")
    wrong_button.config(state="normal")
    get_word()

def remove_word():
    global df_learn
    global foreign
    print(f"removed word: {foreign} (level {chosen_level})")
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

def rebuild_nested_dict():
    global nested_dict
    nested_dict = {}

    for level_number, words in df_learn.groupby('level'):
        nested_dict[level_number] = words.drop(columns='level').to_dict(orient='records')


##Buttons
right_image = PhotoImage(file=os.path.join(BASE_DIR, "images", "right.png"))
right_button = Button(image=right_image, highlightthickness=0,command=remove_word)
right_button.grid(row=2, column=1)

wrong_image = PhotoImage(file=os.path.join(BASE_DIR, "images", "wrong.png"))
wrong_button = Button(image=wrong_image, highlightthickness=0,command=get_word)
wrong_button.grid(row=2, column=0)

nested_dict = {}
df_all, df_learn = empty_words(), empty_words()

def level():
    return selected_level.get()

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
    give_up(f"No Google Sheet named '{FILE_PREFIX}<language>' is shared with the app yet.\n\n"
            "See 'Google Sheets setup' in the README.")

selected_language = StringVar()
selected_language.set(next(iter(languages)))
language_dropdown = OptionMenu(window, selected_language, *languages, command=load_language)
language_dropdown.config(font=("Ariel",20,"bold"))
language_dropdown.grid(row=0,column=0)

flip_timer = window.after(FLIP_TIME_IN_SECONDS*1000, flip_card)

load_language(selected_language.get())

# print(foreign)
# print(translation)


window.mainloop()
