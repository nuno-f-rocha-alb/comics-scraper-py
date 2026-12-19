MetronInfo-1.2.xsd is copied unchanged from https://github.com/Metron-Project/metroninfo (schema/v1.2), MIT licence.
We do not depend on `darkseid` (the Metron lib that writes MetronInfo): importing its handler pulls the whole archive
stack and it needs pycountry>=24.6, which conflicts with comicapi==3.2.0 (pycountry<23).
