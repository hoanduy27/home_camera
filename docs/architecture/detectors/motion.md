# `motion`

!!! info "Status"
    **Built (M2)** inside the camera worker; becomes the `motion` detector in
    M2.5, providing `MOTION`. The algorithm and its defaults don't change.

Each frame is downscaled (default width 320), converted to grey, blurred and
compared with a slowly adapting running-average background. The changed
fraction of pixels is `MOTION.ratio`; at or above `min_area` (default 0.2 %)
the frame counts as moving (`MOTION.moving`). The background absorbs gradual light changes.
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
