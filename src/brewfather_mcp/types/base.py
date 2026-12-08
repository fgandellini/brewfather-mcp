from datetime import datetime, timezone
from enum import StrEnum
from pydantic import AliasChoices, BaseModel, RootModel, Field, PrivateAttr

class ApiData(BaseModel):
    """A detail model that also keeps the whole API response, so tools can show
    the fields that the model does not declare. The client sets it."""

    _api_data: dict = PrivateAttr(default_factory=dict)

    @property
    def api_data(self) -> dict:
        return self._api_data


class Timestamp(BaseModel):
    """Represents a timestamp with seconds and nanoseconds."""

    # Older items store the keys without the leading underscore
    seconds: int = Field(validation_alias=AliasChoices("_seconds", "seconds"))
    nanoseconds: int = Field(default=0, validation_alias=AliasChoices("_nanoseconds", "nanoseconds"))

    def to_datetime(self) -> datetime:
        """Convert the timestamp to a UTC datetime."""
        return datetime.fromtimestamp(self.seconds + (self.nanoseconds / 1e9), timezone.utc)
    
class VersionedModel(BaseModel):
    # Version tracking fields found in API responses (but not always)
    version: str | None = Field(alias="_version", default=None)
    created: Timestamp | None = Field(alias="_created", default=None)
    timestamp: Timestamp | None = Field(alias="_timestamp", default=None)
    timestamp_ms: int | None = Field(alias="_timestamp_ms", default=None)
    rev: str | None = Field(alias="_rev", default=None)

class CarbonationType(StrEnum):
    SUGAR = "Sugar"
    KEG_FORCE = "Keg (Force)"
    CO2_TABS = "CO2 Tabs"

class FgFormula(StrEnum):
    NORMAL = "normal"
    ADVANCED = "adv"

class IbuFormula(StrEnum):
    TINSETH = "tinseth"
    RAGER = "rager"
    GARETZ = "garetz"


class MashStepType(StrEnum):
    INFUSION = "Infusion"
    TEMPERATURE = "Temperature"
    DECOCTION = "Decoction"

class FermentationStepType(StrEnum):
    PRIMARY = "Primary"
    SECONDARY = "Secondary"
    TERTIARY = "Tertiary"
    CONDITIONING = "Conditioning"
    COLD_CRASH = "Cold Crash"
    CARBONATION = "Carbonation"


class TimeUnit(StrEnum):
    DAYS = "days"
    DAY = "day"
    MINUTES = "min"


class MashStep(BaseModel):
    """Single step in a mash schedule"""
    name: str | None = None
    type: MashStepType
    step_temp: float = Field(alias="stepTemp")
    step_time: int = Field(alias="stepTime")
    ramp_time: int | None = Field(alias="rampTime", default=None)
    infuse_temp: float | None = Field(alias="infuseTemp", default=None)
    infuse_amount: float | None = Field(alias="infuseAmount", default=None)
    display_step_temp: float | None = Field(alias="displayStepTemp", default=None)

class MashSchedule(BaseModel):
    """Mash schedule with multiple steps"""
    name: str
    steps: list[MashStep]

class BoilStep(BaseModel):
    """Single step in a boil schedule"""
    name: str
    time: int

class EquipmentProfile(BaseModel):
    """Equipment profile copied into a recipe. Every field is optional: profiles
    differ in which fields they hold, and a missing one must not drop the others.
    Fields not declared here are kept too (model_extra)."""

    name: str | None = None
    batch_size: float | None = Field(alias="batchSize", default=None)
    efficiency: float | None = None
    mash_efficiency: float | None = Field(alias="mashEfficiency", default=None)
    boil_size: float | None = Field(alias="boilSize", default=None)
    boil_time: int | None = Field(alias="boilTime", default=None)

    # Volume settings
    bottling_volume: float | None = Field(alias="bottlingVolume", default=None)
    fermenter_volume: float | None = Field(alias="fermenterVolume", default=None)
    trub_chiller_loss: float | None = Field(alias="trubChillerLoss", default=None)
    post_boil_kettle_vol: float | None = Field(alias="postBoilKettleVol", default=None)
    boil_off_per_hr: float | None = Field(alias="boilOffPerHr", default=None)

    # Mash settings
    mash_tun_dead_space: float | None = Field(alias="mashTunDeadSpace", default=None)
    mash_water_max: float | None = Field(alias="mashWaterMax", default=None)
    mash_water_volume_limit_enabled: bool | None = Field(alias="mashWaterVolumeLimitEnabled", default=None)
    sparge_temperature: float | None = Field(alias="spargeTemperature", default=None)
    grain_temperature: float | None = Field(alias="grainTemperature", default=None)
    ambient_temperature: float | None = Field(alias="ambientTemperature", default=None)

    # Efficiency settings
    efficiency_type: str | None = Field(alias="efficiencyType", default=None)
    calc_mash_efficiency: bool | None = Field(alias="calcMashEfficiency", default=None)
    evaporation_rate: float | None = Field(alias="evaporationRate", default=None)

    # Hop utilization
    hop_utilization: float | None = Field(alias="hopUtilization", default=None)
    calc_aroma_hop_utilization: bool | None = Field(alias="calcAromaHopUtilization", default=None)
    aroma_hop_utilization: float | None = Field(alias="aromaHopUtilization", default=None)
    hopstand_temperature: float | None = Field(alias="hopstandTemperature", default=None)

    # Loss estimates
    fermenter_loss: float | None = Field(alias="fermenterLoss", default=None)
    fermenter_loss_estimate: float | None = Field(alias="fermenterLossEstimate", default=None)

    # Calculation flags
    calc_boil_volume: bool | None = Field(alias="calcBoilVolume", default=None)
    mash_water_formula: str | None = Field(alias="mashWaterFormula", default=None)
    sparge_water_formula: str | None = Field(alias="spargeWaterFormula", default=None)

    model_config = {
        "populate_by_name": True,
        "extra": "allow",
    }

class FermentationStep(BaseModel):
    """Single step in a fermentation schedule"""
    type: FermentationStepType
    step_temp: float = Field(alias="stepTemp")
    step_time: int = Field(alias="stepTime")
    actual_time: int | None = Field(alias="actualTime", default=None)
    display_step_temp: float | None = Field(alias="displayStepTemp", default=None)
    display_pressure: float | None = Field(alias="displayPressure", default=None)
    pressure: float | None = None
    ramp: float | None = None

class FermentationSchedule(BaseModel):
    """Fermentation schedule with multiple steps"""
    name: str
    steps: list[FermentationStep]

    model_config = {
        "populate_by_name": True,
    }

class WaterProfile(BaseModel):
    """Water profile with mineral content and pH"""
    name: str | None = None
    type: str | None = None
    calcium: float | None = None
    magnesium: float | None = None
    sodium: float | None = None
    chloride: float | None = None
    sulfate: float | None = None
    bicarbonate: float | None = None
    ph: float | None = None
    hardness: float | None = None
    alkalinity: float | None = None
    residual_alkalinity: float | None = Field(alias="residualAlkalinity", default=None)

class WaterAdjustment(BaseModel):
    """Water adjustment amounts"""
    calcium: float = 0
    magnesium: float = 0
    sodium: float = 0
    chloride: float = 0
    sulfate: float = 0
    bicarbonate: float = 0
    volume: float
    calcium_chloride: float | None = Field(alias="calciumChloride", default=None)
    calcium_sulfate: float | None = Field(alias="calciumSulfate", default=None)
    magnesium_sulfate: float | None = Field(alias="magnesiumSulfate", default=None)
    sodium_chloride: float | None = Field(alias="sodiumChloride", default=None)
    sodium_bicarbonate: float | None = Field(alias="sodiumBicarbonate", default=None)

class WaterSettings(BaseModel):
    """Complete water profile and adjustment settings"""
    source: WaterProfile
    mash: WaterProfile
    sparge: WaterProfile
    total: WaterProfile
    mash_adjustments: WaterAdjustment = Field(alias="mashAdjustments")
    sparge_adjustments: WaterAdjustment = Field(alias="spargeAdjustments")
    total_adjustments: WaterAdjustment = Field(alias="totalAdjustments")
    enable_sparge_adjustments: bool = Field(alias="enableSpargeAdjustments")
    # Missing on some real recipes (seen on a batch recipe, 2026-12-07)
    mash_ph: float | None = Field(alias="mashPh", default=None)
    acid_ph_adjustment: float | None = Field(alias="acidPhAdjustment", default=None)
    sparge_acid_ph_adjustment: float | None = Field(alias="spargeAcidPhAdjustment", default=None)

    model_config = {
        "populate_by_name": True,
    }
