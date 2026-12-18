"""Verify the final exp30 trial with the original offline replay in a temporary directory."""
from .replay_exp30 import main as replay


def main():
    replay(final=True)


if __name__ == '__main__':
    main()
