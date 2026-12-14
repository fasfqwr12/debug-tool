#ifndef MESDATAUPLOADTHREAD_H
#define MESDATAUPLOADTHREAD_H

#include <QObject>
#include <QThread>
#include "MesDataManger.h"


class MESDataUploadThread : public QObject
{
    Q_OBJECT

public:
    explicit MESDataUploadThread(QObject *parent = nullptr);

public:
    QString FStationName;//站点名称
    QString FMachineCode;//机台编码
    QString FCheckUser;//检测人


    bool MESDataUploadFlag = false;

    QList<QString> WaitingLastFile;

//    void ScanFolderFiles();
    void FileUpload();

signals:
    void sigScanFolderFiles();
    void sigMESUploadError();

private slots:
    void slotScanFolderFiles();

};

#endif // MESDATAUPLOADTHREAD_H
