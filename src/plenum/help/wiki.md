# Wiki

A wiki page holds what the model cannot say about a building: how things in it are named, its history, and its quirks. There is one page per building. People read it, and so do the agents that answer questions from the published model, before they work in the building.

## What belongs on a page

- **Conventions.** How equipment, rooms and points are named in this building, and where the names differ between the drawings, the BMS and what people say. For example: "Boxes on the BMS are named VAV- and a number. The drawings add the building number in the middle."
- **History.** What was renovated, replaced or added, and when. A plant that was converted, a wing that was added, a controls retrofit.
- **Quirks.** What is built or behaves unlike what someone would assume. For example: "There are no cooling towers. Heat is rejected through coils on the air handlers' exhaust."

## What does not belong

Never structure. What serves what, what is in which room, what a meter measures, an equipment's other names, and values with units all belong in the model, in **Spatial**, **Mechanical** and **Utilities**. There they are checked, and published as data that can be counted and joined.

A sentence such as "VAV-301 serves rooms 3218 and 3220" on a page is a second copy. Nothing checks it, and it goes stale the first time the model changes. If you find yourself listing equipment or rooms, build it in the model instead.

Write for someone who has never been in the building. Keep it short: a page is read whole, and it holds at most 20,000 characters.

## The screen

- On the left, every building. A dot marks the ones that have a page. Type in **Filter** to find one by name or code. Tick **Only buildings with a page** to see just those.
- On the right, the selected building's page.

## Write or change a page

1. Select the building.
2. Click **Edit**. On a building with no page yet, click **Write a page**.
3. Type the page. Click **Preview** to see it as it will read, and **Write** to go back to typing.
4. Optionally say why in **Note**. The note is kept with the save.
5. Click **Save**.

The page is plain text with a little Markdown:

- A line that starts with `# `, `## ` or `### ` is a heading.
- A line that starts with `- ` is a bullet. A line that starts with `1. ` is a numbered step.
- Two asterisks on each side of a word make it bold, and one on each side makes it italic.
- A blank line starts a new paragraph.

**Cancel** leaves the page as it was.

## Earlier saves

Every save is kept. Under **History**, click a save to read the page as it was then. Click **Restore this text** to put it in the editor; it becomes the page again when you click **Save**. Click **Back to the current page** to leave it.

## Take a page down

Click **Edit**, delete all the text, and click **Save**. The building has no page again. Its earlier saves are kept, and you can restore one.

## Who can do what

Everyone who signs in can read a page. An admin or an operator can write and change one.

## Publish

Saving a page does not send it anywhere. Readers of the analytics store see a page only after you publish it:

1. Open **Publish**.
2. On the building's row, under **Wiki**, click **Publish…**, then **Publish**, then **Yes, publish**.

After you change a page, its row shows **changed since last publish** until you publish it again. A page does not wait for the building's Spatial area.

If you took a page down after it was published, the row also shows as changed. Publishing it then removes the page from the store.

## The assistant

The assistant can read a page and can save one for you, in your words. It shows you the whole page as it would be and saves when you say so. It does not write a page from the model or from its own assumptions, and it cannot publish.
