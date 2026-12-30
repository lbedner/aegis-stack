"""What a meeting says of the changes it proposed: the lines each came from,
under the card's own rows, each opening the meeting there. The change types
are the tracker's; this only cites, and a deleted meeting's lines go with it."""

from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.change_queue import ChangeDisplayRow, register_evidence
from app.services.meetings.domains.people.queries import quotes
from app.services.meetings.domains.search.service import meeting_link
from app.services.meetings.domains.tracked.queries import lines_of


async def _said(
    db: AsyncSession, change_ids: list[int]
) -> dict[int, list[ChangeDisplayRow]]:
    cited = await lines_of(db, change_ids)
    said = await quotes(db, {line for lines in cited.values() for line in lines})
    return {
        change: [
            ChangeDisplayRow(
                label="Said",
                value=f"{said[line].speaker}: {said[line].text}",
                # The tracker is an operator's, and so are its cards.
                url=meeting_link(said[line].meeting_id, line, overseer=True),
            )
            for line in lines
            if line in said
        ]
        for change, lines in cited.items()
    }


register_evidence("tracker", _said)
