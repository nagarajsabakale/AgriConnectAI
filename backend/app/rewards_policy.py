"""Central internal demo-credit earning policy; values are not money."""

REWARD_POLICY = (
    {
        "key": "farmer_profile",
        "activity": "Complete your farmer profile",
        "points": 20,
        "condition": "Disabled until a separate, meaningful profile-completion workflow exists.",
        "roles": ("FARMER",),
        "enabled": False,
    },
    {
        "key": "farmer_first_listing",
        "activity": "Create your first valid crop listing",
        "points": 10,
        "condition": "Awarded after the first validated listing is saved.",
        "roles": ("FARMER",),
        "enabled": True,
    },
    {
        "key": "farmer_first_allocation",
        "activity": "First trade allocation accepted",
        "points": 25,
        "condition": "Awarded to the farmer after an allocation is persisted; acceptance is not payment or a completed sale.",
        "roles": ("FARMER",),
        "enabled": True,
    },
    {
        "key": "buyer_profile",
        "activity": "Complete your buyer profile",
        "points": 20,
        "condition": "Disabled until a separate, meaningful profile-completion workflow exists.",
        "roles": ("BUYER",),
        "enabled": False,
    },
    {
        "key": "buyer_first_bid",
        "activity": "Place your first valid bid",
        "points": 5,
        "condition": "Awarded after the first valid bid is successfully saved; revisions do not qualify again.",
        "roles": ("BUYER",),
        "enabled": True,
    },
)
