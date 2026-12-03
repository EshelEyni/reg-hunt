"""The mock team. All names are made up, and the emails use a reserved test domain."""

from dataclasses import dataclass

from reg_hunt.world.commits import Person


@dataclass(frozen=True)
class Engineer:
    person: Person
    role: str
    areas: tuple[str, ...]  # Path parts this engineer usually works on.


def _person(name: str) -> Person:
    return Person(name, f"{name.split()[0].lower()}@mock-team.example")


TEAM = (
    Engineer(_person("Noa Shalev"), "developer", ("/en_", "/en/", "en_main")),
    Engineer(_person("Omer Katz"), "developer", ("/esw/", "eswitch")),
    Engineer(_person("Maya Ben-Ami"), "developer", ("fs_", "/steering/")),
    Engineer(_person("Ido Rosen"), "developer", ("/lib/", "cmd", "health", "main.c")),
    Engineer(_person("Tal Mizrahi"), "developer", ()),
)

# The engineer who reads CI failures and files bug reports.
QA = Engineer(_person("Lior Avraham"), "verification engineer", ())


def owner(path: str, fallback_index: int) -> Engineer:
    """The developer who owns a file, or a fallback developer."""
    for engineer in TEAM:
        if any(area in path for area in engineer.areas):
            return engineer
    return TEAM[fallback_index % len(TEAM)]
