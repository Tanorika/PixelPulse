"""Launch the editable Python bridge without a console on Windows."""
from pixelpulse.main import main

if __name__ == "__main__":
    raise SystemExit(main())
