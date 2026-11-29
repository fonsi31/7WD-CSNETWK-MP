"""
peer.py - starting point for one 7 Wonders peer.

This beginner-friendly version reads the player's command-line settings.
The actual UDP connection and game loop will be added when the networking
and session modules are ready.
"""

import argparse

import vlog


def get_arguments():
    """Read the options entered when the program is started."""
    parser = argparse.ArgumentParser(
        description="Start a 7 Wonders peer."
    )

    parser.add_argument(
        "--name",
        required=True,
        help="The display name of this player."
    )
    parser.add_argument(
        "--room",
        required=True,
        help="The room code to join."
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Show detailed send and receive logs."
    )

    return parser.parse_args()


def main():
    """Run the basic command-line setup for a peer."""
    args = get_arguments()

    # Remove accidental spaces around the values.
    player_name = args.name.strip()
    room_code = args.room.strip()

    if not player_name:
        print("[ERROR] Player name cannot be empty.")
        return 1

    if not room_code:
        print("[ERROR] Room code cannot be empty.")
        return 1

    # Tell the logging module whether detailed logs are enabled.
    vlog.set_verbose(args.verbose)

    print("================================")
    print("       7 WONDERS PEER")
    print("================================")
    print(f"Player name : {player_name}")
    print(f"Room code   : {room_code}")
    print(f"Verbose log : {'ON' if args.verbose else 'OFF'}")
    print("--------------------------------")
    print("Basic setup complete.")
    print("The multiplayer connection is not implemented yet.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
