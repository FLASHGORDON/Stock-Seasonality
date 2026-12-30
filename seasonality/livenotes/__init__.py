"""Notes from live TV: what was said on Bloomberg's own free stream, as a headline and a few points. Off until you turn it on.

capture.py    a script of its own: five minutes of the stream's sound -> text. The sound is never written to disk.
store.py      cache/live_notes.db: the transcript and the notes, erased 24 hours after they were said
runner.py     the background loop: capture, have the local news model write the notes, erase what's old
"""
