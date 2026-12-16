-- The in-game tests still pending, one entry each: the ADR it serves (never shown), its name,
-- which character can do it, its steps, and how the result is saved. An entry is removed in the
-- same commit that files its measurement. A new entry goes at the top, so the window lists the
-- newest test first (issue #64); the others keep their order below it.

local _, ns = ...

ns.tests = {
    {
        adr = "addons#51",
        name = "Auction stacks",
        who = "Any character at an auction house.",
        steps = {
            "Open the auction house, search Lesser Healing Potion, and open it so its auctions are listed.",
            "Do the same for Heavy Linen Bandage, then for Mutton Chop.",
            "Buy nothing. Close the auction house and log out.",
        },
        saves = "Recorded on its own each time auctions are listed, and saved when you log out.",
    },
    {
        adr = "0588",
        name = "XP from buff food and the sleeping bag",
        who = "A character with a Cozy Sleeping Bag. Being rested is fine.",
        steps = {
            "Choose one kind of mob that gives good XP, and kill only that kind throughout.",
            "Kill 3 with no food buff and no sleeping bag buff.",
            "Rest in the sleeping bag until its buff has 1 stack, then kill 3.",
            "Rest in it again until the buff has 3 stacks, then kill 3.",
            "Eat a buff food until you are Well Fed, then kill 3.",
            "Right-click the sleeping bag buff to cancel it, then kill 3.",
            "Log out.",
        },
        saves = "Recorded on its own and saved when you log out. Log out soon after: it keeps only its newest 300 entries.",
    },
    {
        adr = "0709",
        name = "A wipe on a dungeon boss",
        who = "Any character in a group dungeon.",
        steps = {
            "If your group dies to a boss, carry on with the run.",
            "Log out after the run.",
        },
        saves = "Recorded on its own and saved when you log out. Nothing to press.",
    },
    {
        adr = "0378",
        name = "An honorable kill in the open world",
        who = "Any character that can fight an enemy-faction player outside a battleground.",
        steps = {
            "Kill an enemy-faction player who awards honor, outside a battleground.",
            "Leave combat and wait a few seconds.",
            "Log out.",
        },
        saves = "Recorded on its own and saved when you log out.",
    },
    {
        adr = "0402",
        name = "A currency gain",
        who = "Any character.",
        steps = {
            "Gain any currency: Honor from a kill, a Darkmoon Prize Ticket, or a Merchant's Favor turn-in.",
            "If a vendor that takes that currency is nearby, spend some.",
            "Log out.",
        },
        saves = "Recorded on its own and saved when you log out.",
    },
    {
        adr = "0464",
        name = "Hardcore and normal Legacy",
        who = "One character on a Hardcore realm and one on any other realm.",
        steps = {
            "Log in the Hardcore character, wait a minute, and press Probe snapshot.",
            "Log out, log in the other character, wait a minute, and press Probe snapshot.",
            "Log out.",
        },
        saves = "Saved when you log out.",
    },
    {
        adr = "0736",
        name = "Vendor stock",
        who = "Any character.",
        steps = {
            "Open a trade supplies or general goods vendor that sells Empty Vial or Coarse Thread.",
            "Open an alchemy supplier that sells Peacebloom in limited stock (the number shown on its icon).",
            "Log out.",
        },
        saves = "Recorded on its own when a vendor window opens, and saved when you log out.",
    },
}
