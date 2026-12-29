---
description: Three small things the live run found (#456) - why a demo that does not name the product is only asked about, what the agent gets to keep to the file it named, and why each item still counts its own tokens
---
# What the live run found (#456)

Code: `_not_named` in `backend/codaf/validation/next_step.py`, `_against` in `backend/codaf/validation/agent_state.py`.

- **A demo that never names the product is a question, never a failure.** `_not_named` compares words that the app has
  already (the points read in a clip), so it costs no model call, and no answer about an item changes. A product can be
  renamed or have two names, so confirming the points is the answer. The step's words do not repeat the name: the agent
  reads them too, and a name is the partner's.
- **It is asked once.** The first answer about a moment of a clip that is still there is the answer to it, so neither the
  next moment nor a later clip asks again. Nothing is stored for this.
- **It misses some wrong demos on purpose.** One clip that names the product or the partner is enough, so another product
  of the same partner, or a wrong second clip, is not asked about.
- **The agent took back which file it was because its state never had the name.** Each item now has `against`: the files,
  marked as untrusted, and "the code in the repository" or "the logs". It goes away as soon as the evidence does.
- **One token count for each clip was not done here.** About half of the model calls only count the text of a prompt. The
  prompt differs for each item, so a count for one is not exact for another. Asking several items in one call shares both.
