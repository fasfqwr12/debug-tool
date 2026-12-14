#ifndef RUNTHREAD_H
#define RUNTHREAD_H

#include <QObject>
#include <QTcpSocket>
#include <QSerialPort>
#include <QSerialPortInfo>
#include <QMutex>
#include "zmotion.h"
#include "zauxdll2.h"
#include "zmccontrol.h"

class runThread : public QObject
{
    Q_OBJECT

public:
    explicit runThread(QObject *parent = nullptr);


private:
    QTcpSocket *socket;
    QMutex mutex;

public:
    ZMCControl* zmccontrol;



signals:
    void sigTask();
    void sigTaksEnd(int);
    void sigOpenLaser();
    void sigLaserScintillation();
    void sigStateEnd(int,int);
    void sigCalibrationData(int,int,bool);
    void sigTestData(int,int,float);

    void sigStateSuccess(int,int);
    void sigDipAngleData(int,int,float);
    void sigAzimuthData(int,int,float);
    void sigTCPConnection();
    void sigTCPStateTestEnd();
    void sigprompt(QString);
    void sigReceiveData(int,int,int);
    void sigCalibrationError(QString);
    void sigCalibration();
    void sigSerialPortJudgmentQualified();

private slots:
    void slotRunTask();
    void slotTransferIp(QString,QString,QString);
    void slotTransferPost(QString,QString,QString);
    void slotTCPConnection();
    void slotSerialPortJudgmentQualified();

public:
    void TCPTestThread(int,int,qintptr);
    void SerialPortTestThread(int,QString);
    void Task();
    float ProtocolAnalysis(QByteArray);


public:
    QList<QString> IpList;
    QList<QString> PostList;

    QList<QList<int>> CalibrationLocatioList;
    QList<QList<int>> TestLocationList;
    QList<QList<int>> CalibrationPulseList;
    QList<QList<int>> TestPulseList;

    QList<QList<int>> CalibrationTimeoutList;
    QList<QList<int>> TestTimeoutList;
    QList<QList<QByteArray>> CalibrationAgreementList;

    int MachineType = 0;
    int DoubleDirection = 0;

    QList<int> ConnectMachineNumber;
    QList<int> ConnectMachineDeviceNumber;

    QList<int> CommunicationSynchronizationList;
    QList<int> CalibrationSynchronizationList;
    QList<int> TestSynchronizationList;

    int ConnectedMachinesTotalNumber;
    double CurrentPosition;

    bool isMiniDetermineSerialPort = 0;
    bool Determineflag = 0;

    bool isAccuracyTest = 0;
    bool isCalibration = 0;
    bool flag = 0;
    bool LaserScintillationEnd = 0;
    bool OpenLaserEnd = 0;
    bool AbnormalTestState = 0;

    bool CommunicationMode = 0;

    QList<QString> SerialPortList;

    QList<QString> JudgmentSerialPortList;
    QList<QString> MachineNameList;
    QList<QString> MachineResultList;

    QList<int> MachineState;
    QList<int> InspectMachineState;

    QByteArray LaserScintillation = QByteArray::fromHex("AA EE FA 00 00 00 00 FA BB FF");
    QByteArray TestProtocol = QByteArray::fromHex("AA EE Fb 00 00 00 00 Fb BB FF");

    QList<int> MachineResult;

    QString DeviceSerialPortSerialPortNumber;
    int DeviceSerialPortSerialPortBaudRate = 19200;


public:
    QSerialPort *DeviceSerialPort;

private:
    QList<QTcpSocket *> ConnectMachineTCP;
    QList<QTcpSocket *> ConnectMachineTCPWaiting;
    QList<QTcpSocket *> ConnectMachineDeviceTCP;
    QList<qintptr> ConnectSocketDescriptor;
};





#endif // RUNTHREAD_H
