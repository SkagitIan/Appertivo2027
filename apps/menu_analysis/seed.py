"""Starter vocabulary of common restaurant ingredients. Idempotent: load_seed() adds what is missing.

Line format: name | aliases (comma separated) | parent | allergens (comma separated)
Parents must appear on an earlier line. Allergens: milk, egg, fish, shellfish, tree_nut, peanut, wheat, soy, sesame.
"""
SEED = {
    "protein": """
beef | steak, ribeye, sirloin, filet mignon, new york strip, flank steak, prime rib | |
ground beef | burger patty, beef patty | beef |
brisket | | beef |
short rib | short ribs | beef |
meatball | meatballs | ground beef |
pork | pork chop, pork loin, carnitas | |
bacon | | pork |
ham | | pork |
sausage | bratwurst, chorizo, kielbasa | pork |
pepperoni | | pork |
pulled pork | | pork |
pork belly | | pork |
chicken | chicken breast, chicken thigh, chicken wing, wings, fried chicken, tenders, chicken tender | |
turkey | | |
duck | | |
lamb | | |
veal | | |
bison | buffalo meat | |
venison | | |
tofu | bean curd | | soy
tempeh | | | soy
""",
    "seafood": """
fish | white fish | | fish
salmon | lox, smoked salmon | fish | fish
cod | fish and chips | fish | fish
halibut | | fish | fish
tuna | ahi | fish | fish
trout | | fish | fish
mahi mahi | mahi | fish | fish
swordfish | | fish | fish
catfish | | fish | fish
tilapia | | fish | fish
anchovy | anchovies | fish | fish
shrimp | prawn, prawns | | shellfish
crab | crab meat, crab cake | | shellfish
dungeness crab | | crab | shellfish
lobster | | | shellfish
scallop | | | shellfish
clam | clams, clam chowder | | shellfish
mussel | | | shellfish
oyster | | | shellfish
calamari | squid | | shellfish
octopus | | | shellfish
""",
    "dairy": """
milk | | | milk
cream | heavy cream, half and half | | milk
butter | | | milk
cheese | | | milk
cheddar | | cheese | milk
mozzarella | | cheese | milk
parmesan | parmigiano, parmigiano reggiano | cheese | milk
swiss | swiss cheese | cheese | milk
provolone | | cheese | milk
feta | | cheese | milk
goat cheese | chevre | cheese | milk
blue cheese | gorgonzola | cheese | milk
cream cheese | | cheese | milk
ricotta | | cheese | milk
pepper jack | | cheese | milk
american cheese | | cheese | milk
yogurt | | | milk
sour cream | | | milk
ice cream | gelato | | milk
whipped cream | | cream | milk
egg | eggs, fried egg, scrambled egg, poached egg | | egg
""",
    "produce": """
onion | onions, caramelized onion | |
red onion | | onion |
green onion | scallion, scallions | |
garlic | | |
tomato | tomatoes, cherry tomato, sun dried tomato | |
lettuce | iceberg, mixed greens, spring mix | |
romaine | | lettuce |
spinach | | |
kale | | |
arugula | | |
cabbage | slaw, coleslaw | |
carrot | | |
celery | | |
bell pepper | peppers, roasted red pepper | |
jalapeno | | |
mushroom | | |
potato | fries, french fries, tater tots, hash browns, mashed potatoes | |
sweet potato | yam | |
corn | | |
cucumber | | |
pickle | | |
avocado | guacamole | |
zucchini | | |
broccoli | | |
cauliflower | | |
asparagus | | |
brussels sprout | brussels sprouts | |
eggplant | | |
squash | butternut squash | |
beet | beets | |
radish | | |
olive | | |
caper | | |
pea | | |
green bean | | |
truffle | | |
seaweed | nori, kelp | |
kimchi | | |
sauerkraut | | |
""",
    "fruit": """
lemon | | |
lime | | |
orange | | |
apple | | |
strawberry | | |
blueberry | | |
raspberry | | |
blackberry | marionberry | |
banana | | |
pineapple | | |
mango | | |
peach | | |
pear | | |
cherry | | |
cranberry | | |
coconut | | |
grape | | |
""",
    "grain": """
bread | toast, sourdough, ciabatta, baguette, focaccia | | wheat
bun | burger bun, brioche | bread | wheat
tortilla | taco shell, wrap | |
pasta | spaghetti, penne, linguine, fettuccine, macaroni, lasagna, ravioli, gnocchi | | wheat
noodle | ramen, udon, lo mein | | wheat
rice | | |
pizza dough | pizza crust | | wheat
quinoa | | |
oat | oatmeal, granola | |
cornmeal | polenta, grits | |
breadcrumb | panko | | wheat
croissant | | | wheat
pita | naan | | wheat
bagel | | | wheat
cracker | | | wheat
crouton | | | wheat
""",
    "legume": """
black bean | | |
chickpea | garbanzo | |
lentil | | |
bean | beans, refried beans | |
hummus | | chickpea | sesame
""",
    "nut_seed": """
almond | | | tree_nut
walnut | | | tree_nut
pecan | | | tree_nut
cashew | | | tree_nut
pistachio | | | tree_nut
peanut | peanut butter | | peanut
pine nut | | | tree_nut
sesame | sesame seed, tahini | | sesame
sunflower seed | | |
""",
    "herb_spice": """
basil | | |
cilantro | | |
parsley | | |
rosemary | | |
thyme | | |
oregano | | |
dill | | |
mint | | |
chive | chives | |
sage | | |
cumin | | |
paprika | | |
chili | chile, chili pepper, red pepper flake | |
cayenne | | |
black pepper | cracked pepper | |
cinnamon | | |
ginger | | |
turmeric | | |
nutmeg | | |
curry | | |
vanilla | | |
saffron | | |
""",
    "sauce": """
ketchup | | |
mustard | dijon | |
mayonnaise | mayo, aioli | | egg
ranch | | | milk
bbq sauce | barbecue sauce | |
hot sauce | sriracha, tabasco | |
salsa | pico de gallo | |
pesto | | | tree_nut
marinara | tomato sauce | |
alfredo | | | milk
vinaigrette | | |
balsamic | | |
soy sauce | tamari | | soy, wheat
teriyaki | | | soy, wheat
hollandaise | | | egg, milk
gravy | | |
tartar sauce | | | egg
chipotle | | |
buffalo sauce | | |
tzatziki | | | milk
worcestershire | | | fish
vinegar | | |
miso | | | soy
olive oil | | |
""",
    "sweet": """
sugar | | |
honey | | |
maple syrup | maple | |
chocolate | cocoa | |
caramel | | |
molasses | | |
""",
    "drink": """
beer | pale ale, ipa, lager, stout, pilsner | | wheat
wine | | |
red wine | | wine |
white wine | | wine |
whiskey | bourbon, scotch | |
vodka | | |
gin | | |
rum | | |
tequila | mezcal | |
champagne | prosecco, sparkling wine | |
coffee | | |
espresso | latte, cappuccino | coffee |
tea | | |
soda | | |
juice | | |
cider | | |
kombucha | | |
""",
}


def parse(block):
    for line in block.strip().splitlines():
        parts = [part.strip() for part in line.split("|")]
        parts += [""] * (4 - len(parts))
        name, aliases, parent, allergens = parts[:4]
        if name:
            yield name, [a.strip() for a in aliases.split(",") if a.strip()], parent, [a.strip() for a in allergens.split(",") if a.strip()]


def load_seed():
    """Add any missing seed ingredients and aliases. Never edits an ingredient that already exists."""
    from apps.menu_analysis.models import Ingredient, IngredientAlias

    created = 0
    for category, block in SEED.items():
        for name, aliases, parent, allergens in parse(block):
            ingredient, was_created = Ingredient.objects.get_or_create(
                name=name, defaults={"category": category, "allergens": allergens, "source": "seed",
                                     "parent": Ingredient.objects.get(name=parent) if parent else None})
            created += int(was_created)
            for alias in aliases:
                if alias != name:
                    IngredientAlias.objects.get_or_create(alias=alias, defaults={"ingredient": ingredient})
    return created
