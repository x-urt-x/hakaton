from .generators.acoustic import AcousticGenerator
from .processors.acoustic import AcousticProcessor

# Add one pair here when a new sensor is implemented.
SENSORS = {'acoustic': (AcousticGenerator, AcousticProcessor)}
