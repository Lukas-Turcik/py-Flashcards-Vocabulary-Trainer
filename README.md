# Introducing Flashcards Vocabulary Trainer
**Flashcards Vocabulary Trainer** is a Python application, inspired by the [100 Days of Code](https://www.udemy.com/course/100-days-of-code/) online course, that helps you with learning the vocabulary of a foreign language by using the Flashcard approach: you are shown a foreign word and after a few seconds, you are shown the translation.

# Features
## Explain me the GUI
After running `main.py` with Python, the first Flashcard is displayed with a randomly chosen foreign word:
<img src="Screenshots/flashcard.png" alt="Flashcard" width="500"><br>
After a few seconds, the translation of the word is shown.

If you knew the translation, you can click on the right green OK button and the word is removed from your list of words to learn. If you click on the red X, the word is kept in the list and will be displayed for review again.

On the top of the GUI, there are three dropdowns:

- **Source file:** the Google Sheet to learn from, one per language (see below). `flash_german` appears as `german`.
- **Scope:** *Words to Learn* shows the words you still have to learn, and the green OK button removes a word from that list. *All Words* shows every word you have ever added, for a review: the green OK button means you still know the word, the red X means you forgot it and puts it back into `words_to_learn`. Nothing is ever removed from *All Words*.
- **Level/Group:** the levels or groups that occur in the chosen source file and scope, numbers first, then names. *(all)* mixes all of them. The list is reloaded whenever you change the source file or the scope, and choosing an entry shows a new card right away.

When you have learned the last word of the chosen level/group, the app tells you and continues with *(all)*.

## Where do I get my words to learn from?
Your words live in Google Sheets, one file per language, so you can use the app on several computers and add words from any browser. Every Google Sheet whose name starts with `flash_` is one language, and the rest of its name is shown in the Source file dropdown: `flash_german` appears as `german`, `flash_english` as `english`.

Each file has two tabs (sheets):

- **`words_to_learn`**: this is the one you fill in. The first row names the columns `foreign`, `translation` and `level`, followed by one word per row:

  <img src="Screenshots/words.png" alt="Words" width="300"><br>

  First column is the foreign word, second column the translation and third column is the level or group: a number (1, 2, 3, ...) or any text, such as `animals` or `Unit 3`. The same word may appear at different levels with different meanings. Keep other content out of this tab: the app rewrites its first three columns when you learn a word, so notes in a fourth column would end up next to the wrong word.

- **`words_to_learn_all`**: created and filled by the app. It contains all the words you have been trying to learn since the start. The words that you click on OK on the Flashcard are deleted from `words_to_learn`, but they stay here. The _all tab comes in handy in case you would like to review again the words you (or your kid in my case) believe you know already 😉 Choose *All Words* in the Scope dropdown to go through them: every word you click the red X on goes back into `words_to_learn`.

When adding new words, you add them only into the `words_to_learn` tab. New words are copied into `words_to_learn_all` when you start the app or choose the language in the dropdown, so that they are saved for repeated review. Changes you make in the sheet while the app is running show up the next time you choose that language or start the app.

Don't run the app on two computers at the same time: each one saves its whole list, so the one that saves last wins.

# Installation and Setup
## Python
- Download the entire project code to your computer (or `git clone` it).
- Install the packages that are not part of the standard Python installation if you don't have them yet:
    - pip install -r requirements.txt
- You can setup the flip time in seconds in the following constant in the 'main.py' file: FLIP_TIME_IN_SECONDS = 5.
- run `main.py` with Python.

## Google Sheets setup
The app logs in to Google with a *service account*: a robot user with a key file instead of a password. You set it up once; afterwards every computer only needs the key file.

1. In the [Google Cloud Console](https://console.cloud.google.com/), create a project (any name will do).
2. Under *APIs & Services → Library*, enable the **Google Sheets API** and the **Google Drive API**. The Drive API is what lets the app find your `flash_*` files.
3. Under *IAM & Admin → Service Accounts*, create a service account (it needs no roles). Open it, go to *Keys → Add key → Create new key → JSON* and download the file.
4. Rename the file to `service_account.json` and put it next to `main.py` on every computer that runs the app. Keep it private: anyone who has it can edit your word lists. It is listed in `.gitignore`, so git will not commit it.
5. Create a Google Sheet per language, for example `flash_german`, with a `words_to_learn` tab as described above.
6. Share each file with the service account's e-mail address as **Editor**. You find the address on the service account's page, or in the key file as `client_email`; it ends in `iam.gserviceaccount.com`. Tip: put all `flash_*` files into one Drive folder and share the folder instead, then every new language file in it works right away.
