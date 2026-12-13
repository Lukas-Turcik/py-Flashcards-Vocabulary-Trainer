# Introducing Flashcards Vocabulary Trainer
**Flashcards Vocabulary Trainer** is a Python application, inspired by the [100 Days of Code](https://www.udemy.com/course/100-days-of-code/) online course, that helps you with learning the vocabulary of a foreign language by using the Flashcard approach: you are shown a foreign word and after a few seconds, you are shown the translation.

# Features
## Explain me the GUI
After running `main.py` with Python, the window opens right away and shows *Loading your words...* while the app connects to Google and reads your source files, which takes a few seconds. The files ticked in the Source File list are read at the same time, so several take hardly longer than one. Then the first Flashcard is displayed with a randomly chosen foreign word:

<img src="Screenshots/flashcard.png" alt="Front of a flashcard: the foreign word, an example sentence in brackets below it and the countdown at the top" width="450"><br>

Click on the card to turn it over and see the translation, or let a timer turn it for you (see *Time in Seconds* below):

<img src="Screenshots/flashcard_back.png" alt="Back of the same flashcard: the translation" width="450"><br>

If you knew the translation, you can click on the right green OK button and the word is marked as learned in that direction (see *Direction* below). Once you know it both ways, it is removed from your list of words to learn. If you click on the red X, the word is kept in the list and will be displayed for review again.

The next card shows right after your click, and the app saves your answer to Google Sheets in the background, one answer after another. If a save fails, for example without internet, the app tells you and the word is back on your list. When you close the window, the app first finishes the saves still under way, which can take a second. A double-click on OK or X answers only one card: a second click within half a second of the first is ignored.

Between the X and the OK button, a counter shows how many words there are in the ticked source files and levels/groups (see below). In *Words to learn* it shows how many are still to learn in the chosen direction, out of every word there, such as *12 out of 40 words left*. The 40 also counts the words you have already learned, both ways ones included, which are only in *All Words* by now. Each OK takes one off the 12 at once. In *All Words* it shows how many words of the current round have not come up yet, out of every word there: the card on show counts as come up, so the last card of a round shows *0 out of 40 words left*, and a new round starts at *39 out of 40 words left*. A word in two ticked files counts twice, as it also comes up twice.

On the top of the GUI, there are two rows of dropdowns and buttons. The first row chooses which words you get:

- **Source File:** the Google Sheets to learn from, one per language (see below). `flash_german` appears as `german`. Tick one file or several: the cards then mix the words of all ticked files, and each card names its file next to the level, such as *Foreign (german, 1)*. *(all)* ticks every file, from the next start on also the ones you create later. A file that cannot be loaded is named in a message and left out, and it is tried again the next time you close the list.
- **Scope:** a button: click it to switch between *Words to learn* and *All Words*. *Words to learn* shows the words you still have to learn in the chosen direction, and the green OK button marks a word as learned in that direction. *All Words* shows every word you have ever added, for a review: the green OK button means you still know the word, the red X means you forgot it and puts it back into `words_to_learn` for the chosen direction. Nothing is ever removed from *All Words*. In *All Words* each word comes up only once in each direction until every word of the ticked files and levels has had its turn. Then a message says you have gone through all of them, and they come up again, each once, in a new order. The word you saw last is not the first of the new round. The app remembers which words you have seen until you close it. *Words to learn* picks its cards at random, so a word you got wrong can come back soon.
- **Level/Group:** the levels or groups that occur in the ticked source files and scope, numbers first, then names. A level with the same name in several files is one entry, and its cards come from all of them. In *Words to learn* only the ones with words still to learn in the chosen direction are listed. Tick one or several; *(all)* mixes all of them. Each card picks one of the ticked levels at random and then a word in it, so every ticked level comes up equally often. The list is reloaded whenever you change the source files, the scope or the direction, and a new choice shows a new card right away.

Source File and Level/Group are lists with tick boxes: click one to open it, tick what you want, then click *OK* or anywhere outside the list to use it. *Escape* closes the list without a change. Ticking *(all)* ticks every box, unticking any box unticks *(all)*, and closing the list with nothing ticked counts as *(all)*. When all ticked names do not fit on the button, it shows how many are ticked, such as *3 levels*.

The app remembers what you ticked in both lists, and the Scope and Direction you chose, in `settings.json` next to `main.py`, and starts with them the next time. A remembered level that has no words left to learn in that scope and direction is left out, and if none is left, *(all)* is ticked. Only your own choices are remembered: when the app moves on to *(all)* because your levels have run out, the levels you ticked stay remembered. If the project folder is synced between computers, for example on Google Drive, they share this choice.

When you have learned the last word of a ticked level/group in the chosen direction, it drops out of the list and the app goes on with the other ticked ones. Once all of them have run out, the app tells you and continues with *(all)*.

The second row controls how each card is shown:

- **Direction:** a button: click it to switch between the two directions. *Foreign -> Translation* shows the foreign word first, *Translation -> Foreign* shows the translation first, so you can practise both ways. Each direction is learned on its own: a word leaves *Words to learn* only once you know it both ways. Changing the direction shows the current word again from the other side, or another word if you have already learned this one that way.
- **Time in Seconds:** *Stopped (click to flip Cards)* (the setting when the app starts) means the card only turns when you click on it. Choose a number from 1 to 15 and a countdown appears at the top of the card; at zero the card turns over by itself. Every new card starts the countdown again. Choose *Stopped (click to flip Cards)* to stop it.

## Where do I get my words to learn from?
Your words live in Google Sheets, one file per language, so you can use the app on several computers and add words from any browser. Every Google Sheet whose name starts with `flash_` is one language, and the rest of its name is shown in the Source File list: `flash_german` appears as `german`, `flash_english` as `english`.

Each file has two tabs (sheets):

- **`words_to_learn`**: this is the one you fill in. The first row names the columns `foreign`, `translation` and `level`, followed by one word per row. The app adds two more columns, `Foreign -> Translation` and `Translation -> Foreign`: `yes` means the word is learned in that direction, empty means it is still to learn. Leave them empty when you add words:

  | foreign | translation | level | Foreign -> Translation | Translation -> Foreign |
  |---|---|---|---|---|
  | der Leim | lepidlo | 1 | yes | |
  | einschärfen | vštepovať / pripomínať | 1 | | |
  | wohl | dobre / asi / pravdepodobne | 2 | | yes |
  | die Wirtschaft (Die Wirtschaft wächst.) | ekonomika (Ekonomika rastie.) | Unit 5 | | |

  First column is the foreign word, second column the translation and third column is the level or group: a number (1, 2, 3, ...) or any text, such as `animals` or `Unit 3`. The same word may appear at different levels with different meanings. Anything in brackets, such as an example sentence in `economy (The economy is the world of money)`, is shown on the card on its own line, a bit smaller than the word. This needs a space before the bracket: a bracket right after a letter, as in `Lass(t) los!`, stays in the word. You may type `yes` into a learned column yourself, or delete it to learn the word that way again. Keep other content out of this tab: the app rewrites its first five columns when you learn a word, so notes in a sixth column would end up next to the wrong word.

- **`words_to_learn_all`**: created and filled by the app. It contains all the words you have been trying to learn since the start. The words that you have learned both ways are deleted from `words_to_learn`, but they stay here. The _all tab comes in handy in case you would like to review again the words you (or your kid in my case) believe you know already 😉 Switch the Scope button to *All Words* to go through them: every word you click the red X on goes back into `words_to_learn` for the chosen direction.

When adding new words, you add them only into the `words_to_learn` tab. New words are copied into `words_to_learn_all` when you start the app or tick the file in the Source File list, so that they are saved for repeated review.

Changes you make in the `words_to_learn` tab while the app is running are not lost. Before every save the app reads that tab again (in the file of the word on the card), puts your click into what it finds there and saves the result. So words you add, translations you correct and `yes` marks you type or delete are picked up at the next save, and a word you have just added comes up in the cards and in the Level/Group list once that save has finished, usually within a second of your click. If the word on the card has meanwhile been deleted or marked as learned in the tab, it makes way for another one. The `words_to_learn_all` tab is left alone while you learn: new words are copied into it only when you start the app or tick the file in the Source File list.

Two computers at the same time are no longer much of a problem: every save starts from what the sheet holds at that moment, so each one keeps what the other has saved before it. Only two saves at the very same moment can still clash.

### Example word lists
The `data` folder of this project holds a small German–Slovak example as two CSV files, `words_to_learn.csv` and `words_to_learn_all.csv`, with the same three columns separated by `;`. The app itself does not read them: they are an offline example of the format, and a quick way to fill a new language file. To use one, open your new `flash_*` Google Sheet, choose *File → Import → Upload*, pick `data/words_to_learn.csv`, select *Insert new sheet(s)* and set the separator to *Custom* `;`. Then rename the new tab to `words_to_learn`.

# Installation and Setup
## Python
- Download the entire project code to your computer (or `git clone` it).
- Install the packages that are not part of the standard Python installation if you don't have them yet:
    - pip install -r requirements.txt
- On Windows, double-click `Flashcards.pyw` to start the app without a command-line window, or make a desktop shortcut to it. `main.py` starts the same app with a command-line window, which shows a few status lines, such as how many new words were copied to `words_to_learn_all`.

## Google Sheets setup
The app logs in to Google with a *service account*: a robot user with a key file instead of a password. You set it up once; afterwards every computer only needs the key file.

1. In the [Google Cloud Console](https://console.cloud.google.com/), create a project (any name will do).
2. Under *APIs & Services → Library*, enable the **Google Sheets API** and the **Google Drive API**. The Drive API is what lets the app find your `flash_*` files.
3. Under *IAM & Admin → Service Accounts*, create a service account (it needs no roles). Open it, go to *Keys → Add key → Create new key → JSON* and download the file.
4. Rename the file to `service_account.json` and put it next to `main.py` on every computer that runs the app. Keep it private: anyone who has it can edit your word lists. It is listed in `.gitignore`, so git will not commit it.
5. Create a Google Sheet per language, for example `flash_german`, with a `words_to_learn` tab as described above (or import the example from the `data` folder, see *Example word lists*).
6. Share each file with the service account's e-mail address as **Editor**. You find the address on the service account's page, or in the key file as `client_email`; it ends in `iam.gserviceaccount.com`. Tip: put all `flash_*` files into one Drive folder and share the folder instead, then every new language file in it works right away.

# Tests
The `tests` folder contains automated tests for the app. They use a fake Google Sheets, so they need no key and no internet, and they never touch your real word lists. Run them from the project folder:

    python tests/test_flashcards.py

The last line tells you how many tests passed. A full run takes about two minutes, because some tests wait for the countdown. If you have pytest installed, `python -m pytest tests` works too.
