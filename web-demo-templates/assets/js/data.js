/* NR Gift Shop v3 — Firenze. Demo data (Italian). Replace with API data later. */

const IMG = {
  // v1 set
  giftStack: "1513885535751-8b9238bd345a", pinkBox: "1549465220-1a8b9238cd48", kraftParcel: "1512909006721-3d6018887383",
  bowPattern: "1607344645866-009c320b63e0", candleFur: "1602874801007-bd458bb1b8b6", candleNight: "1603006905003-be475563bc59",
  heartBouquet: "1526047932273-341f2a7631f9", mug: "1514228742587-6b1558fcca3d", pearls: "1515562141207-7a88fb7ce338",
  faceOil: "1608571423902-eed4a5ad8108", ribbonBox: "1513201099705-a9746e1e201f", balloons: "1530103862676-de8c9debad1d",
  couple: "1520854221256-17451cc331bf", frames: "1513519245088-0e12902e5a38", ceramics: "1610701596007-11502861dcfa",
  amberCandles: "1572726729207-a78d6feb18d7", rings: "1608042314453-ae338d80c427", succulent: "1485955900006-10f4d324d411",
  // v2 set
  wineToast: "1510812431401-41d2bd2722f3", grapes: "1474722883778-792e7990302f", coffeeCheers: "1495474472287-4d71bcdd2085",
  macarons: "1569864358642-9d1684040f43", macaronTower: "1558326567-98ae2405596b",
  wallet: "1627123424574-724758594e93", booksHand: "1519682337058-a94d519337bc", notebook: "1531346878377-a5be20888e57",
  sunglasses: "1511499767150-a48a237f0083", budVases: "1490312278390-ab64016e0aa9", tulips: "1561181286-d3fee7d55364",
  wildBouquet: "1487530811176-3780de880c2d", sunflowers: "1455659817273-f96807779a8a", pastelBouquet: "1563241527-3004b7be0ffd",
  latte: "1509042239860-f550ce710b93", espresso: "1514432324607-a09d9b4aefdd", beans: "1447933601403-0c6688de566e",
  iceTea: "1556679343-c7306c1976bc", tea: "1576092768241-dec231879fc3", honey: "1558642452-9d2a7deb7f62",
  winePour: "1553361371-9b22f78e8b1d", tagliatelle: "1551183053-bf91a1d81141", penne: "1621996346565-e3dbc646d9a9",
  skincare: "1612817288484-6f916006741a", cream: "1620916566398-39f1143ab7be", whiteVase: "1612196808214-b8e1d6145a8c",
  greyVases: "1565193566173-7a0ee3dbe261", pottery: "1493106641515-6b5631de4bb9", cactus: "1459411552884-841db9b3cc2a",
  wreath: "1512389142860-9c449e58a543", sparkCake: "1577998474517-7eeeed4e448a", darkGifts: "1608755728617-aefab37d2edd",
  cupcake: "1576618148400-f54bed99fcfd", xmasTree: "1543258103-a62bdc069871", bookshelf: "1513475382585-d06e58bcb0e0",
  stationery: "1456735190827-d1262f71b8a3", soaps: "1607006344380-b6775a0824a7", leatherBag: "1600857062241-98e5dba7f214",
  earrings: "1535632066927-ab7c9ab60908", solitaire: "1605100804763-247f67b3557e", shellEarrings: "1617038220319-276d3cfab638",
  bracelet: "1573408301185-9146fe634ad0", goldChain: "1602173574767-37ac01994b2a", truffles: "1549007994-cb92caebd54b",
  darkChoc: "1511381939415-e44015466834", cookies: "1499636136210-6f4ee915583e", layerCake: "1571115177098-24ec42ed204d",
  sacher: "1578985545062-69928b1d9587", pannaCotta: "1488477181946-6428a0291777", wineBottle: "1584916201218-f4242ceb4809",
  spices: "1506368249639-73a05d6f6488", serum: "1617897903246-719242758050",
};

const img = (key, w = 700, h) =>
  `https://images.unsplash.com/photo-${IMG[key] || key}?auto=format&fit=crop&w=${w}${h ? `&h=${h}` : ""}&q=72`;

const CATS = ["Fiori", "Pasticceria", "Gastronomia", "Casa", "Bellezza", "Gioielli", "Pelletteria", "Cartoleria", "Box Regalo"];
const OCCASIONS = ["Compleanno", "Anniversario", "Laurea", "Matrimonio", "Natale", "Festa della Mamma", "Grazie"];
const FOR = ["Lei", "Lui", "Coppia", "Bambini", "Colleghi"];

/* p(id, name, cat, price, img, alt, opts) — opts: was, tag ("nuovo"|"top"), occ, for, desc, origin, contents */
const P = (id, name, cat, price, a, b, o = {}) => ({ id, name, cat, price, img: a, alt: b, occ: [], for: [], ...o });

const PRODUCTS = [
  // Fiori
  P(1, "Bouquet Primavera", "Fiori", 49, "pastelBouquet", "wildBouquet", { tag: "top", occ: ["Compleanno", "Festa della Mamma", "Grazie"], for: ["Lei"], origin: "Fiori di Sanremo", desc: "Rose inglesi, ranuncoli e lisianthus in toni cipria, legati a mano con nastro di seta." }),
  P(2, "Tulipani Rosa · 20 steli", "Fiori", 35, "tulips", null, { occ: ["Festa della Mamma", "Grazie"], for: ["Lei", "Colleghi"], origin: "Coltivati in Lombardia", desc: "Venti tulipani a stelo lungo, raccolti la mattina della consegna." }),
  P(3, "Girasoli di Sicilia", "Fiori", 39, "sunflowers", null, { tag: "nuovo", occ: ["Compleanno", "Laurea", "Grazie"], for: ["Lei", "Lui", "Colleghi"], origin: "Ragusa, Sicilia", desc: "Un mazzo di girasoli pieno di sole, per chi ha bisogno di una giornata luminosa." }),
  P(4, "Bouquet di Campo", "Fiori", 55, "wildBouquet", "pastelBouquet", { was: 65, occ: ["Anniversario", "Matrimonio"], for: ["Lei", "Coppia"], origin: "Fiori di Sanremo", desc: "Composizione selvatica e romantica: peonie, eucalipto, rose da giardino." }),
  P(5, "Cuore di Rose", "Fiori", 59, "heartBouquet", null, { tag: "top", occ: ["Anniversario"], for: ["Lei", "Coppia"], origin: "Fiori di Sanremo", desc: "Rose e ranuncoli disposti a cuore. Il gesto più semplice, ancora il più bello." }),
  P(6, "Trio di Vasi a Bocciolo", "Casa", 42, "budVases", "whiteVase", { occ: ["Matrimonio", "Grazie"], for: ["Coppia", "Lei"], origin: "Ceramica di Nove (VI)", desc: "Tre piccoli vasi in gres con base in rovere, per un solo fiore alla volta." }),
  // Pasticceria
  P(7, "Macarons Assortiti · 12", "Pasticceria", 24, "macarons", "macaronTower", { tag: "top", occ: ["Compleanno", "Grazie", "Festa della Mamma"], for: ["Lei", "Colleghi", "Bambini"], origin: "Laboratorio di Oltrarno", desc: "Pistacchio di Bronte, lampone, caffè, vaniglia, limone di Amalfi e cioccolato." }),
  P(8, "Torre di Macarons", "Pasticceria", 38, "macaronTower", "macarons", { occ: ["Matrimonio", "Compleanno"], for: ["Coppia", "Bambini"], origin: "Laboratorio di Oltrarno", desc: "Una piccola torre di 18 macarons pastello, perfetta per un tavolo in festa." }),
  P(9, "Tartufi al Cioccolato", "Pasticceria", 19, "truffles", "darkChoc", { occ: ["Grazie", "Natale", "Anniversario"], for: ["Lei", "Lui", "Colleghi"], origin: "Torino", desc: "Sedici tartufi al cacao con nocciole IGP del Piemonte." }),
  P(10, "Fondente 70% · Trio", "Pasticceria", 14, "darkChoc", "truffles", { occ: ["Grazie", "Natale"], for: ["Lui", "Colleghi"], origin: "Modica, Sicilia", desc: "Tre tavolette di cioccolato di Modica lavorato a freddo: classico, arancia, sale." }),
  P(11, "Biscotti della Nonna", "Pasticceria", 16, "cookies", null, { occ: ["Grazie", "Natale"], for: ["Bambini", "Colleghi"], origin: "Forno di quartiere, Firenze", desc: "Frollini al burro e gocce di cioccolato, in una latta da conservare." }),
  P(12, "Torta Sacher", "Pasticceria", 42, "sacher", null, { occ: ["Compleanno", "Anniversario"], for: ["Lui", "Coppia"], desc: "Cioccolato fondente e confettura di albicocca. Serve 8 persone. Ritiro o consegna a Firenze." }),
  P(13, "Panna Cotta alle Fragole · 6", "Pasticceria", 22, "pannaCotta", null, { tag: "nuovo", occ: ["Festa della Mamma", "Grazie"], for: ["Lei", "Bambini"], desc: "Sei vasetti di panna cotta con fragole fresche e menta." }),
  P(14, "Millefoglie della Domenica", "Pasticceria", 36, "layerCake", null, { occ: ["Compleanno", "Festa della Mamma"], for: ["Lei", "Coppia"], desc: "Sfoglia caramellata e crema chantilly, come nelle migliori pasticcerie fiorentine." }),
  P(15, "Torta di Compleanno", "Pasticceria", 45, "sparkCake", null, { tag: "top", occ: ["Compleanno"], for: ["Bambini", "Lei", "Lui"], desc: "Pan di Spagna, crema al mascarpone e frutti di bosco. Scritta personalizzata inclusa." }),
  P(16, "Cupcake al Limone · 4", "Pasticceria", 18, "cupcake", null, { occ: ["Compleanno", "Grazie"], for: ["Bambini", "Colleghi"], desc: "Con limoni della Costiera Amalfitana e meringa tostata." }),
  // Gastronomia
  P(17, "Rosso Riserva 2019", "Gastronomia", 32, "winePour", "grapes", { tag: "top", occ: ["Anniversario", "Laurea", "Natale"], for: ["Lui", "Coppia"], origin: "Montalcino, Toscana", desc: "Sangiovese in purezza, 24 mesi in botte grande. In cassetta di legno." }),
  P(18, "Cofanetto Barolo", "Gastronomia", 68, "wineBottle", "winePour", { occ: ["Laurea", "Natale", "Matrimonio"], for: ["Lui", "Coppia"], origin: "Langhe, Piemonte", desc: "Una bottiglia di Barolo DOCG con due calici in cristallo." }),
  P(19, "Miele di Acacia", "Gastronomia", 15, "honey", null, { occ: ["Grazie", "Natale"], for: ["Colleghi", "Lei"], origin: "Apicoltura in Val d'Aosta", desc: "Miele crudo di acacia con spargimiele in legno di faggio." }),
  P(20, "Caffè Specialty Firenze", "Gastronomia", 18, "beans", "espresso", { tag: "nuovo", occ: ["Grazie", "Laurea"], for: ["Lui", "Colleghi"], origin: "Torrefazione a Santo Spirito", desc: "Miscela 100% arabica tostata a Firenze. 500 g, in grani o macinato per moka." }),
  P(21, "Kit Espresso", "Gastronomia", 29, "espresso", "latte", { occ: ["Grazie", "Laurea", "Natale"], for: ["Lui", "Coppia", "Colleghi"], desc: "Due tazzine in porcellana, 250 g di caffè e cucchiaini in ottone." }),
  P(22, "Pasta Artigianale · Trio", "Gastronomia", 21, "tagliatelle", "penne", { occ: ["Natale", "Grazie"], for: ["Coppia", "Colleghi"], origin: "Gragnano, Campania", desc: "Tagliatelle, paccheri e penne trafilate al bronzo, essiccate lentamente." }),
  P(23, "Spezie del Mediterraneo", "Gastronomia", 26, "spices", null, { occ: ["Matrimonio", "Natale"], for: ["Coppia"], desc: "Sei spezie in vasetti di vetro: origano di Pantelleria, peperoncino calabrese, finocchietto…" }),
  P(24, "Tè e Tisane · Selezione", "Gastronomia", 19, "tea", "iceTea", { occ: ["Grazie", "Festa della Mamma"], for: ["Lei", "Colleghi"], desc: "Cinque blend in foglia, dal tè verde al bergamotto di Calabria." }),
  // Casa
  P(25, "Vaso Bianco Modernista", "Casa", 58, "whiteVase", "budVases", { tag: "top", occ: ["Matrimonio", "Anniversario"], for: ["Coppia", "Lei"], origin: "Ceramica di Nove (VI)", desc: "Vaso in ceramica opaca dalle forme morbide, modellato a mano. Ogni pezzo è unico." }),
  P(26, "Coppia di Vasi Grigi", "Casa", 46, "greyVases", null, { occ: ["Matrimonio", "Grazie"], for: ["Coppia"], desc: "Due bottiglie in gres grigio perla, per fiori secchi o rami." }),
  P(27, "Candela Ambra e Fico", "Casa", 28, "amberCandles", "candleFur", { occ: ["Grazie", "Compleanno", "Natale"], for: ["Lei", "Colleghi"], origin: "Colata a mano a Firenze", desc: "Cera di soia, note di fico, cedro e vaniglia. 45 ore di combustione." }),
  P(28, "Candela Notte di Cedro", "Casa", 32, "candleNight", "candleFur", { tag: "nuovo", occ: ["Natale", "Anniversario"], for: ["Lui", "Coppia"], desc: "Cedro affumicato, pepe nero e vetiver, in vetro fumé riutilizzabile." }),
  P(29, "Tazze in Ceramica · 4", "Casa", 44, "ceramics", "mug", { occ: ["Matrimonio", "Natale"], for: ["Coppia"], origin: "Deruta, Umbria", desc: "Quattro tazze tornite a mano in smalti avena e sabbia." }),
  P(30, "Cactus in Vaso", "Casa", 15, "cactus", "succulent", { occ: ["Grazie", "Laurea"], for: ["Colleghi", "Bambini"], desc: "Facile, allegro, quasi immortale. Con vaso in terracotta." }),
  // Bellezza
  P(31, "Siero Botanico", "Bellezza", 38, "serum", "faceOil", { tag: "nuovo", occ: ["Compleanno", "Festa della Mamma"], for: ["Lei"], origin: "Formulato in Toscana", desc: "Olio di rosa mosqueta, jojoba e neroli. Leggero, si assorbe in un attimo." }),
  P(32, "Rituale Skincare", "Bellezza", 64, "skincare", "cream", { was: 78, occ: ["Compleanno", "Anniversario", "Festa della Mamma"], for: ["Lei"], desc: "Detergente, tonico, siero e crema in un astuccio regalo." }),
  P(33, "Saponi Artigianali · 4", "Bellezza", 22, "soaps", null, { occ: ["Grazie", "Natale"], for: ["Lei", "Colleghi"], origin: "Saponificio in Puglia", desc: "Olio extravergine pugliese, argilla e fiori secchi. Lavorati a freddo." }),
  P(34, "Crema Mani al Fico", "Bellezza", 19, "cream", null, { occ: ["Grazie", "Festa della Mamma"], for: ["Lei", "Colleghi"], desc: "Crema mani nutriente al burro di karité e fico d'India." }),
  // Gioielli
  P(35, "Orecchini Notte", "Gioielli", 120, "earrings", null, { occ: ["Anniversario", "Matrimonio"], for: ["Lei"], origin: "Laboratorio orafo, Valenza", desc: "Pendenti in argento 925 con zaffiri sintetici e zirconi." }),
  P(36, "Anello Solitario", "Gioielli", 240, "solitaire", "rings", { tag: "top", occ: ["Anniversario", "Matrimonio"], for: ["Lei"], origin: "Valenza (AL)", desc: "Argento rodiato con zircone taglio brillante e pavé laterale." }),
  P(37, "Bracciale Luce", "Gioielli", 180, "bracelet", null, { was: 210, occ: ["Anniversario", "Laurea", "Compleanno"], for: ["Lei"], desc: "Maglie in argento e zirconi che catturano la luce a ogni movimento." }),
  P(38, "Catena Oro Spessa", "Gioielli", 95, "goldChain", null, { tag: "nuovo", occ: ["Compleanno", "Laurea"], for: ["Lei", "Lui"], origin: "Arezzo", desc: "Catena a maglia groumette in ottone placcato oro 18k." }),
  P(39, "Orecchini Conchiglia", "Gioielli", 68, "shellEarrings", null, { occ: ["Compleanno", "Festa della Mamma"], for: ["Lei"], desc: "Conchiglie vere bagnate in oro, ispirate alle spiagge del Salento." }),
  P(40, "Collana di Perle", "Gioielli", 150, "pearls", null, { occ: ["Matrimonio", "Festa della Mamma"], for: ["Lei"], desc: "Perle d'acqua dolce su filo di seta, chiusura in argento." }),
  // Pelletteria & accessori
  P(41, "Borsa a Mano in Cuoio", "Pelletteria", 169, "leatherBag", null, { tag: "top", occ: ["Compleanno", "Anniversario", "Laurea"], for: ["Lei"], origin: "Pelle conciata in Toscana", desc: "Borsa a mano in pelle color cuoio, tracolla removibile. Cucita a mano a Firenze, migliora con gli anni." }),
  P(42, "Portafoglio in Pelle", "Pelletteria", 65, "wallet", null, { occ: ["Laurea", "Natale", "Compleanno"], for: ["Lui"], origin: "Firenze", desc: "Portafoglio bifold in pelle conciata al vegetale. Iniziali in omaggio." }),
  P(44, "Occhiali da Sole Tondi", "Pelletteria", 89, "sunglasses", null, { occ: ["Compleanno", "Laurea"], for: ["Lei", "Lui"], origin: "Cadore, Belluno", desc: "Montatura metallica oro chiaro, lenti verdi polarizzate. Astuccio in pelle." }),
  // Cartoleria
  P(45, "Taccuino in Lino", "Cartoleria", 18, "notebook", "stationery", { occ: ["Laurea", "Grazie"], for: ["Colleghi", "Lui", "Lei"], origin: "Legatoria fiorentina", desc: "Carta avorio 120 g, copertina in lino. Incisione delle iniziali in omaggio." }),
  P(46, "Set da Scrittura", "Cartoleria", 26, "stationery", "notebook", { occ: ["Laurea", "Grazie"], for: ["Colleghi", "Bambini"], desc: "Matite, evidenziatori pastello e un taccuino a puntini." }),
  P(47, "Libri del Mese · 3", "Cartoleria", 30, "booksHand", "bookshelf", { tag: "nuovo", occ: ["Laurea", "Compleanno", "Natale"], for: ["Lei", "Lui"], desc: "Tre romanzi scelti dalla nostra libraia, incartati in carta di Varese." }),
  // Box regalo
  P(48, "Box Dolce Vita", "Box Regalo", 79, "darkGifts", "ribbonBox", { tag: "top", occ: ["Compleanno", "Anniversario", "Grazie"], for: ["Lei", "Coppia"], desc: "Il nostro best seller: tutto ciò che rende bella una giornata italiana.", contents: ["Candela Ambra e Fico", "Macarons · 6", "Miele di Acacia", "Biglietto scritto a mano"] }),
  P(49, "Box Aperitivo", "Box Regalo", 69, "wineToast", "winePour", { occ: ["Laurea", "Grazie", "Natale"], for: ["Lui", "Coppia", "Colleghi"], desc: "L'aperitivo toscano, in una scatola.", contents: ["Rosso Riserva 2019", "Taralli pugliesi", "Olive taggiasche", "Due calici"] }),
  P(50, "Box Colazione", "Box Regalo", 49, "coffeeCheers", "espresso", { tag: "nuovo", occ: ["Festa della Mamma", "Grazie", "Compleanno"], for: ["Lei", "Coppia"], desc: "Per una domenica mattina lenta.", contents: ["Caffè Specialty 250 g", "Biscotti della Nonna", "Miele di Acacia", "Tazza in ceramica"] }),
  P(51, "Box Natale Fiorentino", "Box Regalo", 89, "xmasTree", "wreath", { occ: ["Natale"], for: ["Coppia", "Colleghi", "Lei", "Lui"], desc: "Panettone artigianale e tutto il calore delle feste.", contents: ["Panettone classico 1 kg", "Vin Santo del Chianti", "Candela Notte di Cedro", "Decorazione in vetro"] }),
  P(52, "Box Classica", "Box Regalo", 59, "ribbonBox", "darkGifts", { occ: ["Compleanno", "Anniversario"], for: ["Lei", "Lui"], desc: "Carta kraft, nastro di seta fucsia e tre piccole meraviglie.", contents: ["Fondente 70% · Trio", "Saponi artigianali · 2", "Taccuino in lino"] }),
  P(53, "Box Sorpresa", "Box Regalo", 39, "kraftParcel", "bowPattern", { occ: ["Grazie", "Compleanno"], for: ["Lei", "Lui", "Colleghi", "Bambini"], desc: "Dicci per chi è e il budget: scegliamo noi tre sorprese.", contents: ["3 sorprese scelte da noi", "Spago e ceralacca", "Biglietto"] }),
];

const OCC_TILES = [
  ["Compleanno", "sparkCake"], ["Anniversario", "couple"], ["Laurea", "booksHand"],
  ["Matrimonio", "ceramics"], ["Natale", "xmasTree"], ["Festa della Mamma", "tulips"],
];

const POSTS = [
  { t: "Dodici regali sotto i 30 € che sembrano il doppio", c: "Guida", d: "6 min", img: "kraftParcel" },
  { t: "L'aperitivo perfetto, in tre ricette toscane", c: "Ricette", d: "4 min", img: "wineToast" },
  { t: "Cosa scrivere su un biglietto (quando non sai cosa scrivere)", c: "Diario", d: "5 min", img: "notebook" },
  { t: "In visita ai ceramisti di Nove", c: "Artigiani", d: "8 min", img: "pottery" },
];

const SHIPPING = {
  standard: { label: "Standard", note: "Italia, 24/48 ore", fee: 5.9 },
  express: { label: "Express in giornata", note: "Firenze, ordini entro le 13:00", fee: 9.9 },
  pickup: { label: "Ritiro in negozio", note: "Via Esempio 12, Firenze", fee: 0 },
};
const PAYMENTS = { carta: ["Carta di credito", 0], paypal: ["PayPal", 0], satispay: ["Satispay", 0], contrassegno: ["Contrassegno", 3] };
const FREE_SHIP = 60;

/* v3: one picture per category (category circles on the home page) */
const CAT_IMG = {
  Fiori: "pastelBouquet", Pasticceria: "macarons", Gastronomia: "winePour", Casa: "whiteVase", Bellezza: "serum",
  Gioielli: "earrings", Pelletteria: "leatherBag", Cartoleria: "notebook", "Box Regalo": "ribbonBox",
};
