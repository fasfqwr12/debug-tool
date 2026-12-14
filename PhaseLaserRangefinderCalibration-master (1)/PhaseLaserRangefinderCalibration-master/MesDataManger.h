#ifndef MESDATAMANGER_H
#define MESDATAMANGER_H

#include <QObject>
#include <QNetworkAccessManager>
#include <QNetworkRequest>
#include <QNetworkReply>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonArray>
#include <QJsonValue>
#include <iostream>


class MesDataManger : public QObject
{
    Q_OBJECT
private:
    explicit MesDataManger(QObject *parent = nullptr);


private:
    static MesDataManger* obj;

public:
    static MesDataManger* getObj()
    {
        if(obj == nullptr)
            obj =  new MesDataManger();
        return obj;
    }

public:
    bool RangeAccuracy_check(QString FResult,float curDis,QList<std::pair<float,float>> sl,int std_bioazhun,QString FNote);
    bool rangingDis_check(float testDistance,float TestValue,int std_bioazhun);
    bool alignment_check(QString FResult);
    bool timeout_check(int FUpperValue,int FLowerValue,int FTestValue,float dis);
    bool ProductInformation_check(QString FVoltageCalibration, QString FSoftwareVerificationCode,QString FSoftwareVersion,QString FProductCode,QString FResult);
    bool DipAngle_check(QString FStationName,QString FMachineCode,QString FCheckDate,QString FCheckUser,QString FSN,QString FResult, QList<QString> DipAngleResultList , QList<QString> DipAngleTestList ,float DipAngleStandard);
    bool Azimuth_check(QString FStationName,QString FMachineCode,QString FCheckDate,QString FCheckUser,QString FSN,QString FResult, QList<QString> AzimuthResultList , QList<QString> AzimuthTestList , float AzimuthStandard);
    bool AngleCalibration_check(QString FStationName,QString FMachineCode,QString FCheckDate,QString FCheckUser,QString FSN,QString FResult, QList<QString> AngleCalibrationResultList , QList<QString> AngleCalibrationTestList);
    bool Angle_check(QString FStationName,QString FMachineCode,QString FCheckDate,QString FCheckUser,QString FSN,QString FResult,QString FNote,QString CalibrationNote,QString CalibrationResult, QList<QString> AngleCalibrationResultList , QList<QString> AngleCalibrationTestList,QString DipAngleNote,QString DipAngleResult,QList<QString> DipAngleResultList , QList<QString> DipAngleTestList ,float DipAngleStandard,QString AzimuthNote,QString AzimuthResult,QList<QString> AzimuthResultList , QList<QString> AzimuthTestList , float AzimuthStandard);
    bool Phase_check(QString FStationName,QString FMachineCode,QString FCheckDate,QString FCheckUser,QString FSN,QString FResult,QString FNote,QString CalibrationNote,QString CalibrationResult, QList<QString> CalibrationResultList , QList<QString> CalibrationTestList,QString TestNote,QString TestResult,QList<QString> TestResultList , QList<QString> TestList ,QList<QString> TestErrorStandardList);

public:
    void setMesInfo(QString FStationName,QString FMachineCode,QString FCheckUser,QString FSN)
    {
        this->FStationName = FStationName;
        this->FMachineCode = FMachineCode;
        this->FCheckUser = FCheckUser;
        this->FSN = FSN;
    }

public:
    QString FStationName;
    QString FMachineCode;
    QString FCheckUser;
    QString FSN = "001";


signals:

};



#endif // MESDATAMANGER_H
