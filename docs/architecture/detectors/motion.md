# `motion`

!!! info "Status: built (M2, detector since M2.5)"
    Provides `MOTION`. Moved out of the camera worker in M2.5; the algorithm
    and its defaults didn't change.

```yaml
detectors:
  motion: {threshold: 25, min_area: 0.002, width: 320, blur: 5, learning_rate: 0.05}
```

Each frame is downscaled (default width 320), converted to grey, blurred and
compared with a slowly adapting running-average background. The changed
fraction of pixels is `MOTION.ratio`; at or above `min_area` (default 0.2 %)
the frame counts as moving (`MOTION.moving`). `MOTION.mask_bbox` is the
bounding box of all changed pixels in frame coordinates (`None` when nothing
changed). The background absorbs gradual light changes.
Plugins debounce further with *sustained motion*: movement must last a few
seconds, and still frames shorter than a gap tolerance (2 s) don't restart
the count.

!!! warning "Limits of pixel motion"
    Anything that changes pixels counts: a TV, a pet, curtains in a draught,
    and **the camera itself moving**. Such motion can keep `inactivity` from
    ever firing, or clear an alert with nobody there. In the M2 live test a
    camera nudge (view shifted ~20 px, exposure readjusted) changed 29 % of
    the pixels and sent a false "Movement again". No threshold separates that
    from a person: a shifted view changes more pixels than someone walking
    in. Pixel motion is therefore only a cheap trigger; presence will come
    from a person detector with tracking / optical flow
    ([D-014](../decisions.md#d-014)).
