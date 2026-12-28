---
description: Times in a demo (#453) - why the model writes and is given "m:ss" text, what happens to a reply with a time after the end of the clip, and what a raised reader version does not repair
---
# Times in a demo (#453)

Code: `backend/codaf/validation/demo.py`. Tests: the "times" part of `tests/test_validation_readers_w4.py`.

- **Never ask a model for a time as a number of seconds.** It sometimes wrote 1:10 as 110. Clips under a minute cannot show it, so test across 1:00.
- **One form both ways:** `"m:ss"` text in the reply (`start`, `end`) and in the moments given to the model. Fixed code turns it into seconds. Everywhere else, the record and the API included, a time stays a number of seconds (`start_s`, `end_s`).
- **A wrong time is a wrong shape.** The check for a time after the end is part of the shape given to `gateway.ask`, so it uses that function's one repeat. A question is never sent with its video more than twice, whatever is wrong with the replies.
- **One time after the end refuses the whole reply.** In the reading that led to this, 1:00 came as 100 in a clip of 120 s: inside the clip, and wrong. So the times that fit cannot be trusted either. After two such replies `match` is `unusable` and `read_points` raises `invalid_reply`; the log says "a time after the end of the video".
- **A whole second is as exact as the form gets.** The second in which the clip ends counts as inside, and is stored as the clip's length.
- **A moment typed by the owner that is after the end of this clip is given without its time.** The prompt says no time is after the end, and wrong moments were seen to lead to wrong answers.
- **A raised reader version repairs only what Check asks again.** Items that are settled keep their old times, and so do the points of a demo that was already read. Nothing in the record shows which of those are wrong.
