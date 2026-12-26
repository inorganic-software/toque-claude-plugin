# Without Python

Python 3.9 or later is at https://www.python.org/downloads/: offer it first. Without it there is nothing here that reads
their file, so the list has to come ready from the program where it is: the person exports it, or arranges it in their
spreadsheet. You do not open it to help.

1. The folder, in the one of the project, and then `DIR` is `toque-campaigns/NAME`:

   ```sh
   mkdir -p toque-campaigns && printf '*\n' > toque-campaigns/.gitignore && mkdir -m 700 toque-campaigns/NAME
   ```

2. They save the list in it as `recipients.csv`, and what it needs is this:
   - UTF-8, with commas. In Excel, "CSV UTF-8": with a Spanish Excel it has semicolons, and those do not work.
   - The first row has the names of the columns: `phone` for the phone, and for the others one word with only letters.
   - Phones of nine digits, that start with 6 or 7, with no prefix, spaces or dots.
   - Only the people and the columns of this message.
3. Go on in step 5. Only the check says what is wrong, by the number of the row, and the person corrects it in their
   program. Nobody has counted who was left out: ask them if it has as many messages as they expected.

Over 204800 bytes, where the check says that large campaigns are not available, they make several lists, each with the
first row, and each one is a campaign with a folder of its own.
