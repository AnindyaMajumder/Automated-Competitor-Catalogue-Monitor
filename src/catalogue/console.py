from progress.bar import Bar

SUFFIX = "%(index)d/%(max)d  %(percent)d%%  eta %(eta_td)s"


# Create a one-line progress bar; it stays silent when output is not a terminal (e.g. CI).
def progress_bar(label: str, total: int) -> Bar:
    return Bar(f"{label:<9}", max=max(total, 1), suffix=SUFFIX)
