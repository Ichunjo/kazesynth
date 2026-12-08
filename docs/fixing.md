# Fixing an encode

Encodes fail, get cancelled, or turn out to need a small change after they are done.
Kazé has three ways to deal with this, and they differ in how much work they redo.

| Action   | TUI | CLI               | Works on                  | Redoes                                       |
| -------- | --- | ----------------- | ------------------------- | -------------------------------------------- |
| Retry    | `r` | `kaze retry 3`    | failed or cancelled jobs  | every task that is not done, from the start  |
| Continue | `R` | `kaze continue 3` | failed or cancelled jobs  | the rest of the video, then audio and mux    |
| Patch    | `P` | `kaze patch 3 …`  | finished jobs             | a few frame ranges, then the mux             |

Jobs that were stopped when Kazé closed count as cancelled, so retry and continue work on them too.

## Retry

Retry makes the job pending again.
Tasks that are already done are skipped, and every other task starts from the beginning.
If the audio is done and the video failed halfway, the audio is kept and the video is encoded again from frame 0.

This is the right choice when you changed the script, or when the encode failed early.

## Continue a stopped encode

When a long x264 or x265 encode stops near the end, starting again from frame 0 wastes hours.
Continue keeps the video that is already encoded, and encodes only the rest.

To do this, Kazé cuts the partial video just before its last IDR frame,
because the encoder can only start cleanly from such a frame.
It encodes the rest into `<name>.part1.<ext>` next to the output.
When the encode finishes, Kazé joins the parts into the output file and deletes them.
The join writes a new copy of the video before it replaces the old one, so you need that much free disk space.

Audio tasks and the mux start again from the beginning, since they are short.

### What continue needs

- **IDR frames.**

    An encode with open GOPs cannot continue.
    x265 uses open GOPs unless `open-gop` is false;
    presets made by Kazé already set it to false.

- **The same script.**

    Kazé checks that the script still has the same number of frames,
    but it cannot see other changes.
    If you change the script,
    a retry is the safe choice.

- **No flags that count frames from the start of the clip.**

    These flags block continue.

    | Encoder | Flags                                                                                                               |
    | ------- | ------------------------------------------------------------------------------------------------------------------- |
    | both    | `--qpfile`, your own `--zones`, `--pass`, `--stats`, `--seek`, `--frames`                                           |
    | x264    | `--tcfile-in`                                                                                                       |
    | x265    | `--zonefile`, `--dhdr10-info`, `--dolby-vision-rpu`, `--analysis-load`, `--analysis-save`, `--field`, `--interlace` |

    [Zones](encoders.md#zones) given through `KAZE_ZONES` are fine. Kazé moves them to the new start for you.

A retry, or a change to the job, encodes the video again from frame 0 and deletes any old parts.

## Patch frames of a finished encode

Sometimes a finished encode has a short part that needs fixing,
such as a few broken frames or a scene that needs a different filter.

A patch lets you change the script and encode only the frames that changed, then mux again.

```bash
kaze patch 3 1200-1450 30000-30200
```

In the TUI, `P` asks for the same ranges.
The end of a range is its last frame, as in `KAZE_ZONES`, and a single number such as `1200` is one frame.
Ranges can be separated by spaces or commas.

Each range grows to the IDR frames around it,
because the new frames must fit cleanly between the old ones.
The task log, in the job details of the TUI or with `kaze log`, shows which frames Kazé actually encodes again.
The video only changes when the whole patch succeeds, so a failed patch leaves the file as it was,
and retry or continue runs the patch again.

A patch has the same limits as continue.
It also needs the encoded video file, so it does not work on a job with `keep_intermediates = false`.
The script must keep the same number of frames.
