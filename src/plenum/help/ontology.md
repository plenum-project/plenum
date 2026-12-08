# Ontology check

The ontology check reads the whole model, spatial, mechanical and utilities, and lists what the ontology does not accept. The ontology Plenum follows is Brick; after a run the page says which release it checked against.

## Run it

1. Choose **Ontology check** in the list of pages on the left.
2. Click **Run the check**. On a large model it takes a while.
3. **conforms** means nothing was found. Otherwise each finding is a row: what is wrong, and on what.

The result is not kept. Run it again after you change the model.

## Fix a finding

Most findings mean the model is wrong: a class that does not fit, a link the ontology does not allow. Fix it where it was built (Spatial, Mechanical or Utilities) and run the check again.

## When the model is right and the rule is too narrow

Leave the model as built and approve the finding as a deviation:

1. On the finding, choose **Approve deviation** and type why the model is right as built.
2. Choose **Approve**.

An approved deviation no longer counts as a violation. It is listed under the findings with who approved it, when and why, and it goes into the Brick export so a reader can see it. **Revoke** takes the approval back. If the model changes so the deviation no longer applies, the page says so.

Only an operator or an admin runs the check and approves deviations.

## The Brick in use, and a newer release

The box under the buttons names the Brick the model is checked against: its version, the release file it came from, who loaded it and when. If the model uses classes that this Brick deprecates, the box lists them with the class Brick names in their place.

Nothing tells Plenum that Brick has published a newer release; someone looks on Brick's releases page. To move to one:

1. Download `Brick.ttl` from Brick's releases page.
2. Click **Check a newer release** and choose the file. The model is checked twice, against the Brick in use and against the new release, so it takes about twice as long as the check. Nothing is loaded.
3. Read what the release changes for the model:
   - **violations**, **warnings** and **approved deviations that still apply**, before and after.
   - **Approved deviations whose rule Brick reworded.** The approval still applies, but its reason was written for Brick's old words. Both are shown; read them again.
   - **Approved deviations this release no longer reports.** Brick now accepts what was approved, so there is nothing left to deviate from. After loading, revoke them.
   - **New findings**, and **findings this release no longer reports**.
   - **Classes the model uses that this release changes**: deprecated, with the class to use, or no longer in the release.
4. Click **Load Brick …** to make it the Brick in use, or **Discard**. Loading runs the check again, against the new release.

An upgrade never approves, drops or carries a deviation. Every run of the check matches the approvals to its findings again, so after a load they are whatever the new release makes them. The summary is kept with the release: **What this release changed when it was loaded**.

Only an admin checks, loads or discards a release. Everyone can read the box.
