# Kestrel Collaborative Arm: Operator Manual

## Specifications

The Kestrel is a six-axis collaborative robot arm. It has a maximum payload of 12 kg and a reach of 1,300 mm. Repeatability is plus or minus 0.03 mm. The arm weighs 33 kg and runs on 100 to 240 volt mains power.

The arm is rated IP54, which protects it against dust and splashing water. The permitted operating temperature is 0 to 45 degrees Celsius.

## Installation

Mount the arm on a surface that can withstand a tipping torque of at least 1,500 Nm. Leave a clearance of 500 mm around the base for cable routing. The controller cabinet must stand within 5 metres of the arm, the length of the supplied cable.

## Safety

The arm stops automatically when contact force exceeds 150 newtons. Safety zones are configured in the Perch software. In reduced-speed mode the tool speed is limited to 250 mm per second, which is required whenever a person is inside the collaborative zone.

The emergency stop button on the teach pendant cuts power to all joints. After an emergency stop, the arm can only be restarted from the teach pendant, never remotely.

## Maintenance

Inspect the joint seals every 500 operating hours. Replace the gearbox lubricant every 8,000 operating hours or every two years, whichever comes first. Recalibrate the arm after any collision or after it has been moved to a new mounting surface.

## Error Codes

E-104 means a joint temperature above 80 degrees Celsius. Let the arm cool down for 30 minutes before restarting.

E-217 means communication with the controller was lost. Check the controller cable and restart the controller.

E-305 means the payload is above the configured limit. Reduce the payload or update the payload setting in Perch.

E-412 means an encoder fault in one of the joints. Do not restart the arm; contact Halvard service.

## Warranty

The Kestrel has a warranty of 36 months from delivery, covering parts and labour. The warranty is void if the arm is opened by anyone other than a certified Halvard technician.
