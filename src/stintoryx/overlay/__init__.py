"""Input overlay, Qt-free half: configuration, input history, sampler and the read-only LMU source.

Runs only inside the overlay's own process (stintoryx.ui.overlay.worker). It is separate from the general LIVE
source (stintoryx.live), which stays blocked.
"""
