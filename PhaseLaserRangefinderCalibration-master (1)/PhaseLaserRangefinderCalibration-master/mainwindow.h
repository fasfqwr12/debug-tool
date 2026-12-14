#ifndef MAINWINDOW_H
#define MAINWINDOW_H

#include <QMainWindow>
#include <QSerialPort>
#include <QSerialPortInfo>
#include "zmotion.h"
#include "zauxdll2.h"
#include "zmccontrol.h"
#include "pulsestandardinterface.h"
#include "runthread.h"
#include "serialportip.h"
#include "MESDataUploadThread.h"
#include "scanbarcode.h"

QT_BEGIN_NAMESPACE
namespace Ui { class MainWindow; }
QT_END_NAMESPACE

class MainWindow : public QMainWindow
{
    Q_OBJECT

public:
    MainWindow(QWidget *parent = nullptr);
    ~MainWindow();

public:
    QList<int> ConnectMachineNumber;

    QList<QList<int>> CalibrationLocatioList;

    QList<QList<int>> TestLocationList;

    QList<QList<int>> CalibrationPulseList;

    QList<QList<int>> TestPulseList;

    QList<QList<int>> ErrorStandardList;

    QList<QList<int>> CalibrationIsAerodynamicList;

    QList<QList<int>> TestIsAerodynamicList;

    int MachineType = 0;


    QString FileTestItemName;
    bool isEmergencyStop;
    bool isCalibration;
    bool isAccuracyTest;
    QList<QString> IpList;
    QList<QString> PostList;
    QString FStationName;//站点名称
    QString FMachineCode;//机台编码
    QString FCheckUser;//检测人
    bool CommunicationMode = 0;
    QList<QString> SerialPortList;

    QList<bool>AerodynamicList = {0,0,0};

    QList<QByteArray>PneumaticTargetOpenAgreement = {QByteArray::fromHex("01 05 00 00 FF 00 8C 3A"),QByteArray::fromHex("01 05 00 01 FF 00 DD FA"),QByteArray::fromHex("01 05 00 02 FF 00 2D FA")};
    QList<QByteArray>PneumaticTargetOpenAgreementReply = {QByteArray::fromHex("7F 7D FF 01 E7 31"),QByteArray::fromHex("7F 7D FD 01 45 01"),QByteArray::fromHex("7F 7D FB 01 A5 0B")};
    QList<QByteArray>PneumaticTargetCloseAgreement = {QByteArray::fromHex("01 05 00 00 00 00 CD CA"),QByteArray::fromHex("01 05 00 01 00 00 9C 0A"),QByteArray::fromHex("01 05 00 02 00 00 6C 0A")};
    QList<QByteArray>PneumaticTargetCloseAgreementReply = {QByteArray::fromHex("7F 7D FF FF FF 65 0D"),QByteArray::fromHex("7F 7D FD FF FF C7 3D"),QByteArray::fromHex("7F 7D FB FF FF 27 EB 00")};

private:
    runThread* p_runThread;
    ZMCControl* zmccontrol;
    SerialPortIP* p_serialportip;
    ScanBarcode* p_scanbarcode;
    PulseStandardInterface* p_pulsestandardinterface;
    MESDataUploadThread* p_MESDataUploadThread;

    QSerialPort *DeviceSerialPort;

public:
    void ColorStatusSettings(int,int);
    void AdjustWindow();
    QString ReadCurrentWifi();
    void SaveResults();
    void DeviceParameter();
    bool ObtainMachineCode();
    bool ConnectWIFI(QString);
    bool ClearComputerSerialPort();
    bool SerialPortAutoAllocation();
    bool DeviceOpenSerialPort();

private slots:
    void slotTransferCalibrationLocatioList(QList<QList<int>>);
    void slotTransferTestLocationList(QList<QList<int>>);
    void slotTransferCalibrationPulseList(QList<QList<int>>);
    void slotTransferTestPulseList(QList<QList<int>>);
    void slotTransferErrorStandardList(QList<QList<int>>);
    void slotTransferCalibrationTimeoutList(QList<QList<int>>);
    void slotTransferTestTimeoutList(QList<QList<int>>);


    void slotTaksEnd(int);
    void slotOpenLaser();
    void slotLaserScintillation();
    void slotStateSuccess(int,int);
    void slotStateEnd(int,int);
    void slotprompt(QString);
    void slotTransferIp(QList<QString>);
    void slotTransferPost(QList<QString>);
    void slotTestData(int,int,float);
    void slotCalibrationData(int,int,bool);
    void slotTimer();
    void slotMESUploadError();
    void slotMachineCode(QList<QString>);
    void slotTCPStateTestEnd();
    void slotCommunicationMode(int);

private slots:
    void on_PB_DeviceConnection_clicked();

    void on_PB_Motion_clicked();

    void on_PB_Reset_clicked();

    void on_PB_PulseInterface_clicked();

    void on_PB_Test_clicked();

    void on_CB_Calibration_stateChanged(int arg1);

    void on_CB_AccuracyTest_stateChanged(int arg1);

    void on_PB_TCPStateTest_clicked();

    void on_PB_AxisEmergencyStop_clicked();

    void on_PB_IPInterface_clicked();

    void on_PB_MESDataUpload_clicked();

    void on_PB_RefreshSerialPort_clicked();

    void on_tabWidget_currentChanged(int index);

    void on_PB_ClearSerialPort_clicked();

    void on_CB_MachineType_currentIndexChanged(int index);

    void on_CB_DoubleDirection_currentIndexChanged(int index);


private:
    Ui::MainWindow *ui;
};
#endif // MAINWINDOW_H
