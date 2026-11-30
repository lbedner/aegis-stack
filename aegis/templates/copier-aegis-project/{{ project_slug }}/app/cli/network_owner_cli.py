"""``network-owner``: who owns a client's network
(``backend/security/network_owner.py``).

``refresh`` downloads MaxMind's newest GeoLite2-ASN file (the scheduler does
it weekly); ``lookup`` names the network an address belongs to.
"""

import typer

from app.cli import theme
from app.components.backend.security import network_owner

app = typer.Typer(help="Who owns a client's network, and whether it rents out servers.")


@app.command()
async def refresh() -> None:
    """Download the newest network owner file."""
    if not await network_owner.refresh():
        theme.bad("Off: set MAXMIND_ACCOUNT_ID and MAXMIND_LICENSE_KEY.", err=True)
        raise typer.Exit(1)
    theme.good(f"Downloaded {network_owner.path()}.", err=True)


@app.command()
def lookup(ip: str) -> None:
    """The network ``IP`` belongs to, and whether it is a hosting provider."""
    owner = network_owner.lookup(ip)
    if owner is None:
        theme.bad(f"No owner known for {ip}.", err=True)
        raise typer.Exit(1)
    kind = "hosting" if owner.hosting else "not hosting"
    typer.echo(f"AS{owner.asn} {owner.name} ({kind})")
