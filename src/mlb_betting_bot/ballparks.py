from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Ballpark:
    park_id: str
    name: str
    latitude: float
    longitude: float
    roof_type: str = "outdoor"
    altitude_ft: int = 0

    @property
    def roof_type_code(self) -> int:
        if self.roof_type == "dome":
            return 2
        if self.roof_type == "retractable":
            return 1
        return 0

    @property
    def is_dome(self) -> int:
        return int(self.roof_type == "dome")

    @property
    def is_retractable(self) -> int:
        return int(self.roof_type == "retractable")


# Retrosheet park IDs observed in the 2016-2025 local mart. Coordinates are
# ballpark-level approximations used for weather joins and stable park context.
BALLPARKS: dict[str, Ballpark] = {
    "ANA01": Ballpark("ANA01", "Angel Stadium", 33.8003, -117.8827, altitude_ft=160),
    "ARL02": Ballpark("ARL02", "Globe Life Park", 32.7513, -97.0825, altitude_ft=550),
    "ARL03": Ballpark("ARL03", "Globe Life Field", 32.7473, -97.0842, "retractable", 550),
    "ATL02": Ballpark("ATL02", "Turner Field", 33.7353, -84.3895, altitude_ft=1050),
    "ATL03": Ballpark("ATL03", "Truist Park", 33.8908, -84.4678, altitude_ft=1050),
    "BAL12": Ballpark("BAL12", "Oriole Park at Camden Yards", 39.2839, -76.6217),
    "BIR01": Ballpark("BIR01", "Rickwood Field", 33.5022, -86.8553, altitude_ft=600),
    "BOS07": Ballpark("BOS07", "Fenway Park", 42.3467, -71.0972),
    "BST01": Ballpark("BST01", "BB&T Ballpark at Historic Bowman Field", 41.2436, -77.0470),
    "BUF05": Ballpark("BUF05", "Sahlen Field", 42.8810, -78.8737, altitude_ft=600),
    "CHI11": Ballpark("CHI11", "Guaranteed Rate Field", 41.8300, -87.6338, altitude_ft=600),
    "CHI12": Ballpark("CHI12", "Wrigley Field", 41.9484, -87.6553, altitude_ft=600),
    "CIN09": Ballpark("CIN09", "Great American Ball Park", 39.0979, -84.5082, altitude_ft=550),
    "CLE08": Ballpark("CLE08", "Progressive Field", 41.4962, -81.6852, altitude_ft=650),
    "DEN02": Ballpark("DEN02", "Coors Field", 39.7560, -104.9942, altitude_ft=5200),
    "DET05": Ballpark("DET05", "Comerica Park", 42.3390, -83.0485, altitude_ft=600),
    "DUN01": Ballpark("DUN01", "TD Ballpark", 28.0037, -82.7865),
    "DYE01": Ballpark("DYE01", "Field of Dreams", 42.4976, -91.0537, altitude_ft=950),
    "FTB01": Ballpark("FTB01", "Fort Bragg Field", 35.1350, -79.0060, altitude_ft=250),
    "HOU03": Ballpark("HOU03", "Minute Maid Park", 29.7573, -95.3555, "retractable", 50),
    "KAN06": Ballpark("KAN06", "Kauffman Stadium", 39.0517, -94.4803, altitude_ft=900),
    "LON01": Ballpark("LON01", "London Stadium", 51.5386, -0.0164),
    "LOS03": Ballpark("LOS03", "Dodger Stadium", 34.0739, -118.2400, altitude_ft=520),
    "MEX02": Ballpark("MEX02", "Estadio Alfredo Harp Helu", 19.4056, -99.0892, altitude_ft=7350),
    "MIA02": Ballpark("MIA02", "loanDepot park", 25.7781, -80.2197, "retractable"),
    "MIL06": Ballpark("MIL06", "American Family Field", 43.0280, -87.9712, "retractable", 600),
    "MIN04": Ballpark("MIN04", "Target Field", 44.9817, -93.2776, altitude_ft=850),
    "MNT01": Ballpark("MNT01", "Hiram Bithorn Stadium", 18.4165, -66.0733),
    "NYC20": Ballpark("NYC20", "Citi Field", 40.7571, -73.8458),
    "NYC21": Ballpark("NYC21", "Yankee Stadium", 40.8296, -73.9262),
    "OAK01": Ballpark("OAK01", "Oakland Coliseum", 37.7516, -122.2005),
    "OMA01": Ballpark("OMA01", "TD Ameritrade Park Omaha", 41.2667, -95.9320, altitude_ft=1050),
    "PHI13": Ballpark("PHI13", "Citizens Bank Park", 39.9061, -75.1665),
    "PHO01": Ballpark("PHO01", "Chase Field", 33.4455, -112.0667, "retractable", 1080),
    "PIT08": Ballpark("PIT08", "PNC Park", 40.4469, -80.0057, altitude_ft=750),
    "SAC01": Ballpark("SAC01", "Sutter Health Park", 38.5804, -121.5130, altitude_ft=25),
    "SAN02": Ballpark("SAN02", "Petco Park", 32.7073, -117.1566),
    "SEA03": Ballpark("SEA03", "T-Mobile Park", 47.5914, -122.3325, "retractable"),
    "SEO01": Ballpark("SEO01", "Gocheok Sky Dome", 37.4982, 126.8670, "dome"),
    "SFO03": Ballpark("SFO03", "Oracle Park", 37.7786, -122.3893),
    "SJU01": Ballpark("SJU01", "Estadio Hiram Bithorn", 18.4165, -66.0733),
    "STL10": Ballpark("STL10", "Busch Stadium", 38.6226, -90.1928, altitude_ft=450),
    "STP01": Ballpark("STP01", "Tropicana Field", 27.7682, -82.6534, "dome"),
    "TAM02": Ballpark("TAM02", "George M. Steinbrenner Field", 27.9803, -82.5067),
    "TOK01": Ballpark("TOK01", "Tokyo Dome", 35.7056, 139.7519, "dome"),
    "TOR02": Ballpark("TOR02", "Rogers Centre", 43.6414, -79.3894, "retractable"),
    "WAS11": Ballpark("WAS11", "Nationals Park", 38.8730, -77.0074),
    "WIL02": Ballpark("WIL02", "MLB Little League Classic", 41.2436, -77.0470),
}


def get_ballpark(park_id: str | None) -> Ballpark | None:
    if not park_id:
        return None
    return BALLPARKS.get(str(park_id))
