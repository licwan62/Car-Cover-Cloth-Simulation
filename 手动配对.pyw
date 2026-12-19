"""Local pairing launcher, accepts a dropped SVG or AI file."""
import sys
from scripts.illustrator.generate_sewing_svg import main

if __name__ == "__main__":
    sys.argv.insert(1, "--pair")
    main(include_svg=True, compact=True, choose_output=True)
