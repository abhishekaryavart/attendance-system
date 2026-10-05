
3 results
Analyzed
Ran command
…\mobile_app > ipconfig

Windows IP Configuration


Wireless LAN adapter Local Area Connection* 1:  

   Media State . . . . . . . . . . . : Media dis

                                               0.1.058:dfd2:a682%15
   Default Gateway . . . . . . . . . : 192.168.0
Exit code 0
Ran background command
…\mobile_app > powershell -Command "Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.*' } | Select-Object InterfaceAlias, IPAddress"
Where-Object : The term '.IPAddress' is not 
recognized as the name of a cmdlet, function,   








~~~~~~~~~~~~~~~~~~~~~~~~~~~~res ...wask the     
    + CategoryInfo          : ObjectNotFound:   
   (.IPAddress:String) [Where-Object], Comman   
  dNotFoundException
    + FullyQualifiedErrorId : CommandNotFoundE  
   xception,Microsoft.PowerShell.Commands.Whe  
  reObjectCommand
Exit code 1
Checked command status
Checked command status
Ran command
…\mobile_app > cmd /c "ipconfig | findstr /i IPv4"
   IPv4 Address. . . . . . . . . . . : 192.168.0







                                               0.100
Exit code 0
Ran command
…\mobile_app > cmd /c "ipconfig"

Windows IP Configuration


Wireless LAN adapter Local Area Connection* 1:  

   Media State . . . . . . . . . . . : Media dis

                                               0.1.058:dfd2:a682%15
   Default Gateway . . . . . . . . . : 192.168.0
Exit code 0
Ran background command
…\mobile_app > powershell -Command "(ipconfig) -match 'adapter|IPv4'"
Wireless LAN adapter Local Area Connection* 1:
Wireless LAN adapter Local Area Connection* 2:
Wireless LAN adapter Wi-Fi:
   IPv4 Address. . . . . . . . . . . : 192.168.0




                                               0.100
Exit code 0
Checked command status


Request Timeout Error ka Reason aur Fix
1. Error kyu aa raha hai?
Mobile App me apiBaseUrl abhi http://10.0.2.2:5000/api set hai.

Android Emulator par: 10.0.2.2 kaam karta hai.
Physical Real Mobile Phone par: 10.0.2.2 kaam nahi karta kyunki mobile phone ko PC ke local Wi-Fi IP Address ki zaroorat hoti hai.
2. Solution (Physical Phone par chalane ke liye):
PC aur Mobile dono ko SAME Wi-Fi network par connect karein.
PC ka IP Address check karein: Command prompt me ipconfig chalayein. Aapka Wi-Fi IPv4 Address mil jayega (jaise: 192.168.0.100 ya 192.168.1.5).

lib/utils/constants.dart
 file me IP update karein:
dart
static const String apiBaseUrl = 'http://<AAPKA_PC_IP>:5000/api';
// Example: 'http://192.168.0.100:5000/api'
Backend Server running rakhein:
cmd
cd backend;.
python app.py
New APK build karein:
cmd
flutter build apk --release
3. Agar Aap Emulator chalayein hain:
Backend server (python app.py) PC par chalu hona chahiye.
Emulator ke andar browser kholkar http://10.0.2.2:5000/api/health check karein.



pyinstaller --clean AttendanceSystem.spec

..\backend\venv\Scripts\pyinstaller --clean AttendanceSystem.spec

python -m PyInstaller --clean AttendanceSystem.spec







. Desktop Admin Portal (
yes
AttendanceSystem.exe
)
Username: admin_dev
Password: DevTestAdmin123!








3. SSH tunnel दोबारा शुरू करें

अपने सामान्य SSH command का उपयोग करें:

ssh -N -L 15432:127.0.0.1:5432 yogmath@118.139.164.30

Password या SSH key manually enter करें। Password को किसी prompt या source code में share न करें।

4. Tunnel running होने के बाद नया PowerShell खोलें

Port check करें:

Test-NetConnection 127.0.0.1 -Port 15432