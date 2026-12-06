# Kobo-merge-database-old-to-new
Transfer reading percentage, last read date &amp; collection from an old Kobo device database to a new Libra Colour.
Made by ChatGPT codex.
Archived for public use here.

First transfer the same books to the new device, eject but also restart the device for the DB file to update.
Have your old device DB file (from a backup) and a new device DB file (from the device).

Check what books too match:
py -3 "C:\temp\kobo_db_report.py" "C:\Temp\H2O_KoboReader.sqlite" "C:\Temp\New_KoboReader.sqlite"

Check the CSV details:
py -3 "C:\temp\kobo_format_plan.py" "C:\Temp\H2O_KoboReader.sqlite" "C:\Temp\New_KoboReader.sqlite" "C:\Temp\Kobo_H2O_formatplan.csv"

Merge:
py -3 "C:\temp\kobo_merge.py" "C:\Temp\H2O_KoboReader.sqlite" "C:\Temp\New_KoboReader.sqlite" "C:\Temp\KoboReader.sqlite"

Optional:
py -3 "C:\temp\kobo_collection_report.py" "C:\Temp\H2O_KoboReader.sqlite" "C:\Temp\New_KoboReader.sqlite"


Placed the merged "C:\Temp\KoboReader.sqlite" on the new device, eject & restart the device.
