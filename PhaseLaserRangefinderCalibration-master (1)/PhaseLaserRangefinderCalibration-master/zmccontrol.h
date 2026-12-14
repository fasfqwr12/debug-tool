#ifndef ZMCCONTROL_H
#define ZMCCONTROL_H
#include <QObject>
#include "zmotion.h"
#include "zauxdll2.h"



class ZMCControl : public QObject
{
    Q_OBJECT
public:
    explicit ZMCControl(QObject *parent = nullptr);


private:
    ZMC_HANDLE handle = NULL;
    int ifIdle;
    float isunits1 = 277.7778;


public:
    int DeviceConnection(char*);
    int DisConnect();
    int SetMotionParameters();
    int Reset(int);
    int AbsoluteMotion(int,int);
    int AxisEmergencyStop();
    float GetCurPos(int);
    unsigned int GetInState(int);
    unsigned int GetOutState(int);
    int SetOutState(int,int);
    bool OperatingLicense = 0;

};


#endif // ZMCCONTROL_H
